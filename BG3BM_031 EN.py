# ==============================================================================
# ==================== ЧАСТЬ 1: ИМПОРТЫ, КОНСТАНТЫ И SPLASH-ОКНО ==============
# ==============================================================================
import os
import re
import sys
import json
import shutil
import zipfile
import tempfile
import subprocess
import urllib.request
import xml.etree.ElementTree as ET

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QSlider, QFileDialog, QMessageBox,
    QFrame, QScrollArea, QCheckBox, QInputDialog, QSpinBox, QComboBox,
    QGridLayout, QDialog, QProgressBar, QTextEdit
)
from PyQt5.QtCore import Qt, QEvent, QThread, pyqtSignal, QTimer

program_version = '0.3.1-EN'
program_author = 'Riko464'


class StartupSplashDialog(QDialog):
    """Startup progress window displaying version, author, and initialization stages."""
    def __init__(self):
        super().__init__(None, Qt.Window | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
        self.setWindowTitle(f"BG3 Body & Outfit Morpher {program_version} — by {program_author}")
        self.setFixedSize(460, 145)
        self.setStyleSheet("""
            QDialog { background-color: #232528; color: #f0f0f0; }
            QLabel { color: #e6e6e6; font-size: 12px; }
            QProgressBar {
                border: 1px solid #44484d;
                border-radius: 4px;
                background-color: #1a1c1e;
                text-align: center;
                color: #ffffff;
                font-weight: bold;
                height: 20px;
            }
            QProgressBar::chunk { background-color: #3a7ebf; border-radius: 3px; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        lbl_header = QLabel(f"<b>BG3 Body &amp; Outfit Morpher {program_version}</b> &nbsp;|&nbsp; Created by <b>{program_author}</b>")
        lbl_header.setStyleSheet("font-size: 13px; color: #7fb3d5;")
        layout.addWidget(lbl_header)

        self.lbl_step = QLabel("Starting application...")
        layout.addWidget(self.lbl_step)

        self.pbar = QProgressBar()
        self.pbar.setRange(0, 100)
        self.pbar.setValue(5)
        layout.addWidget(self.pbar)

    def set_progress(self, percent, text):
        self.pbar.setValue(max(0, min(100, int(percent))))
        self.lbl_step.setText(text)
        QApplication.processEvents()


_APP_INSTANCE = QApplication.instance() or QApplication(sys.argv)
_APP_INSTANCE.setStyleSheet(
    "QToolTip { color: #1e1e1e; background-color: #ffffe1; border: 1px solid #767676; padding: 4px; }"
)

_SPLASH = StartupSplashDialog()
_SPLASH.show()
_SPLASH.set_progress(15, "Loading NumPy & SciPy math libraries...")

import numpy as np
from scipy.spatial import cKDTree

_SPLASH.set_progress(35, "Initializing VTK & PyVista 3D engine...")

import vtk
import pyvista as pv
from pyvistaqt import QtInteractor

_SPLASH.set_progress(55, "Loading application modules...")

# ==============================================================================
# ==================== ЧАСТЬ 2: БАЗОВЫЕ УТИЛИТЫ И ПРЕФИКСЫ РАС =================
# ==============================================================================
def get_app_dir():
    """Returns the folder where the .exe is located (when frozen) or the .py script directory."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

def _split_lod_name(name):
    """Separates the base mesh name from the LOD suffix (e.g., 'Body_Mesh_LOD1' -> ('Body_Mesh', 1))."""
    m = re.search(r'(?:[._-]lod\s*(\d+))$', name, flags=re.IGNORECASE)
    if m:
        return name[:m.start()], int(m.group(1))
    return name, None

def _extract_race_gender_prefix(name):
    """Extracts the prefix up to and including the second underscore (e.g., 'HUM_FS_NKD_Body_A' -> 'HUM_FS_')."""
    stem = os.path.splitext(os.path.basename(name))[0]
    first = stem.find("_")
    if first != -1:
        second = stem.find("_", first + 1)
        if second != -1:
            return stem[:second + 1].upper()
    return stem[:6].upper()

_MASTER_BODY_OUTFIT_PREFIXES = {
    "LARGE_M_":  ("HUM_MS_", "TIF_MS_", "HRC_M_"),
    "LARGE_F_":  ("HUM_FS_", "TIF_FS_", "HRC_F_"),
    "COMMON_M_": ("HUM_M_",  "TIF_M_"),
    "COMMON_F_": ("HUM_F_",  "TIF_F_"),
}

def _get_outfit_prefixes_for_body(body_name_or_prefix):
    """Returns tuple of outfit prefixes served by the given body (supports Large_*/Common_* master bodies)."""
    pref = _extract_race_gender_prefix(body_name_or_prefix)
    return _MASTER_BODY_OUTFIT_PREFIXES.get(pref, (pref,))

# ==============================================================================
# ==================== ЧАСТЬ 3: ПОИСК LSLIB И GRANNY2.DLL ======================
# ==============================================================================
_GH_API_HOST = "api." + "github.com"
_GH_WEB_HOST = "github.com"
_LSLIB_REPO = "Norbyte/lslib"

def get_lslib_dir():
    return os.path.join(get_app_dir(), "Tools", "LSLib")

def get_dae_cache_dir():
    local_app = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(local_app, "BG3_Body_Morpher", "dae_cache")

def get_gr2_patcher_dir():
    return os.path.join(get_app_dir(), "Tools", "Gr2Patcher")

def find_divine_exe():
    """Recursively searches for Divine.exe inside Tools/LSLib."""
    base = get_lslib_dir()
    if not os.path.isdir(base):
        return None
    for root, _, files in os.walk(base):
        if "Divine.exe" in files:
            return os.path.join(root, "Divine.exe")
    return None

def find_lslib_dll():
    """Recursively searches for LSLib.dll inside Tools/LSLib (e.g., Packed/LSLib.dll)."""
    base = get_lslib_dir()
    if not os.path.isdir(base):
        return None
    for root, _, files in os.walk(base):
        if "LSLib.dll" in files:
            return os.path.join(root, "LSLib.dll")
    return None

def _find_granny2_in_registry_and_steam():
    """Finds Granny2.dll via Windows Registry (Steam/GOG) and Steam libraryfolders.vdf."""
    candidates = []
    try:
        import winreg
        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 1086940", "InstallLocation"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games\1456460669", "path"),
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        ]
        for hive, subkey, val_name in reg_paths:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, val_name)
                    if not val:
                        continue
                    val = os.path.normpath(val)
                    candidates.append(os.path.join(val, "bin", "Granny2.dll"))
                    candidates.append(os.path.join(val, "steamapps", "common", "Baldurs Gate 3", "bin", "Granny2.dll"))

                    vdf_path = os.path.join(val, "steamapps", "libraryfolders.vdf")
                    if os.path.exists(vdf_path):
                        with open(vdf_path, "r", encoding="utf-8", errors="ignore") as vf:
                            for lib_dir in re.findall(r'"path"\s+"([^"]+)"', vf.read()):
                                clean_lib = os.path.normpath(lib_dir.replace("\\\\", "\\"))
                                candidates.append(os.path.join(clean_lib, "steamapps", "common", "Baldurs Gate 3", "bin", "Granny2.dll"))
            except OSError:
                continue
    except Exception:
        pass

    for c in candidates:
        if os.path.exists(c):
            return c
    return None

def _scan_shallow_for_granny2():
    """Fast scan across local Tools, AppData, workspace folders, and drive roots for Granny2.dll."""
    deep_roots = []
    app_dir = os.path.abspath(get_app_dir())
    deep_roots.extend([os.path.join(app_dir, "Tools"), app_dir, os.path.dirname(app_dir)])

    for env_var in ("LOCALAPPDATA", "APPDATA"):
        p = os.environ.get(env_var)
        if p and os.path.isdir(p):
            deep_roots.append(p)

    for root_dir in deep_roots:
        if not os.path.isdir(root_dir):
            continue
        root_depth = root_dir.rstrip("\\/").count(os.sep)
        for cur_root, dirs, files in os.walk(root_dir):
            for f in files:
                if f.lower() == "granny2.dll":
                    return os.path.join(cur_root, f)
            if cur_root.rstrip("\\/").count(os.sep) - root_depth >= 6:
                dirs[:] = []

    skip_dirs = {
        "windows", "$recycle.bin", "system volume information", "programdata",
        "appdata", "node_modules", ".git", "__pycache__", "recovery", "perflogs"
    }
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        drive = f"{letter}:\\"
        if not os.path.exists(drive):
            continue
        root_depth = drive.rstrip("\\/").count(os.sep)
        for cur_root, dirs, files in os.walk(drive):
            for f in files:
                if f.lower() == "granny2.dll":
                    return os.path.join(cur_root, f)
            if cur_root.rstrip("\\/").count(os.sep) - root_depth >= 3:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if d.lower() not in skip_dirs and not d.startswith(".")]

    return None

def ensure_granny2_dll(divine_exe=None, parent=None, silent=False):
    """Automatically locates Granny2.dll and replicates it into Tools/LSLib and Tools/Gr2Patcher."""
    target_dirs = []
    if divine_exe:
        target_dirs.append(os.path.dirname(os.path.abspath(divine_exe)))
    lslib_dll = find_lslib_dll()
    if lslib_dll:
        target_dirs.append(os.path.dirname(os.path.abspath(lslib_dll)))
    target_dirs.append(get_gr2_patcher_dir())
    target_dirs.append(get_app_dir())

    unique_dirs = []
    for d in target_dirs:
        if d and d not in unique_dirs:
            unique_dirs.append(d)

    found_dll = None
    for d in unique_dirs:
        cand = os.path.join(d, "Granny2.dll")
        if os.path.exists(cand):
            found_dll = cand
            break

    if not found_dll:
        found_dll = _find_granny2_in_registry_and_steam()
    if not found_dll:
        found_dll = _scan_shallow_for_granny2()

    app = QApplication.instance()
    if (not found_dll or not os.path.exists(found_dll)) and not silent and app is not None:
        reply = QMessageBox.question(
            parent,
            "Granny2.dll Not Found Automatically",
            "Could not automatically locate 'Granny2.dll' on your drives.\n\n"
            "Would you like to select 'Granny2.dll' manually (usually inside your game's 'bin' folder)?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes
        )
        if reply == QMessageBox.Yes:
            dll_path, _ = QFileDialog.getOpenFileName(
                parent, "Select Granny2.dll", "", "Granny2.dll (Granny2.dll);;DLL Files (*.dll)"
            )
            if dll_path and os.path.exists(dll_path):
                found_dll = dll_path

    if found_dll and os.path.exists(found_dll):
        primary_target = None
        for d in unique_dirs:
            try:
                os.makedirs(d, exist_ok=True)
                dst = os.path.join(d, "Granny2.dll")
                if os.path.abspath(found_dll) != os.path.abspath(dst):
                    shutil.copy2(found_dll, dst)
                if primary_target is None:
                    primary_target = dst
            except OSError:
                continue
        return primary_target or found_dll

    if not silent:
        dest_hint = unique_dirs[0] if unique_dirs else get_gr2_patcher_dir()
        raise FileNotFoundError(
            "Granny2.dll is required for compressed GR2 files.\n"
            f"Please copy 'Granny2.dll' from your game's 'bin' folder into:\n{dest_hint}"
        )
    return None

# ==============================================================================
# ==================== ЧАСТЬ 4: C#-КОД ПРЯМОГО ПАТЧЕРА .GR2 ====================
# ==============================================================================
import threading
import hashlib

_PATCHER_BUILD_LOCK = threading.Lock()
_PATCHER_BUILD_ATTEMPTED = False

_GR2_PATCHER_CS = '''using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Loader;
using OpenTK.Mathematics;
using LSLib.Granny.GR2;
using LSLib.Granny.Model;

public class Gr2PatcherApp
{
    static string LslibDir = "";

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetDllDirectory(string lpPathName);

    static void EnsureNativeGranny2SearchPath(string patcherDir, string lslibDir)
    {
        string[] candidateDirs = new[]
        {
            patcherDir,
            lslibDir,
            AppContext.BaseDirectory,
            Environment.CurrentDirectory
        };

        string validDirWithGranny = "";
        foreach (var dir in candidateDirs)
        {
            if (string.IsNullOrWhiteSpace(dir) || !Directory.Exists(dir)) continue;
            string g2Path = Path.Combine(dir, "Granny2.dll");
            if (File.Exists(g2Path))
            {
                validDirWithGranny = dir;
                try { NativeLibrary.TryLoad(g2Path, out _); } catch { }
                break;
            }
        }

        string targetSearchDir = !string.IsNullOrEmpty(validDirWithGranny) ? validDirWithGranny : patcherDir;
        try { Environment.CurrentDirectory = targetSearchDir; } catch { }
        try { SetDllDirectory(targetSearchDir); } catch { }

        string curPath = Environment.GetEnvironmentVariable("PATH") ?? "";
        string prefix = string.Join(";", candidateDirs.Where(d => !string.IsNullOrWhiteSpace(d) && Directory.Exists(d)).Distinct());
        if (!string.IsNullOrEmpty(prefix))
        {
            Environment.SetEnvironmentVariable("PATH", prefix + ";" + curPath);
        }
    }

    public static int Main(string[] args)
    {
        if (args.Length < 5)
        {
            Console.Error.WriteLine("Usage: Gr2Patcher <lslib_dll> <orig_gr2> <out_gr2> <orig_bin> <new_bin>");
            return 1;
        }

        string lslibDll = Path.GetFullPath(args[0]);
        LslibDir = Path.GetDirectoryName(lslibDll)!;
        string patcherDir = Path.GetFullPath(AppContext.BaseDirectory);

        EnsureNativeGranny2SearchPath(patcherDir, LslibDir);

        AssemblyLoadContext.Default.Resolving += (ctx, name) =>
        {
            string candidate = Path.Combine(LslibDir, name.Name + ".dll");
            if (File.Exists(candidate)) return ctx.LoadFromAssemblyPath(candidate);
            return null;
        };

        try
        {
            return RunDirectVertexPatch(args[1], args[2], args[3], args[4]);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.ToString());
            return 4;
        }
    }

    static bool IsClothOrProxyMesh(Mesh m)
    {
        string name = (m.Name ?? "").ToLowerInvariant();
        if (name.Contains("collision") || name.Contains("_proxy") || name.Contains("proxy_") || name.Contains("_sim"))
            return true;

        var ext = m.ExtendedData;
        if (ext != null && ext.Occluder != 0)
            return true;

        return false;
    }

    static int RunDirectVertexPatch(string origGr2, string outGr2, string origBin, string newBin)
    {
        byte[] origBytes = File.ReadAllBytes(origBin);
        byte[] newBytes = File.ReadAllBytes(newBin);

        float[] origF = new float[origBytes.Length / 4];
        float[] newF = new float[newBytes.Length / 4];
        Buffer.BlockCopy(origBytes, 0, origF, 0, origBytes.Length);
        Buffer.BlockCopy(newBytes, 0, newF, 0, newBytes.Length);

        int refCount = Math.Min(origF.Length / 3, newF.Length / 3);
        if (refCount == 0) return 1;

        var root = new Root();
        object? origHeader = null;
        object? origMagic = null;
        using (var fs = File.OpenRead(origGr2))
        {
            var reader = new GR2Reader(fs);
            reader.Read(root);
            var rFlags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            origHeader = reader.GetType().GetProperty("Header", rFlags)?.GetValue(reader)
                      ?? reader.GetType().GetField("Header", rFlags)?.GetValue(reader);
            origMagic = reader.GetType().GetProperty("Magic", rFlags)?.GetValue(reader)
                     ?? reader.GetType().GetField("Magic", rFlags)?.GetValue(reader);
        }

        if (root.Meshes != null)
        {
            foreach (var m in root.Meshes)
            {
                if (IsClothOrProxyMesh(m)) continue;

                var verts = m.PrimaryVertexData?.Vertices;
                if (verts == null) continue;

                for (int i = 0; i < verts.Count; i++)
                {
                    var v = verts[i];
                    var p = v.Position;
                    int bestIdx = -1;
                    float bestDistSq = 0.025f;

                    for (int j = 0; j < refCount; j++)
                    {
                        int j3 = j * 3;
                        float dx = p.X - origF[j3];
                        float dy = p.Y - origF[j3 + 1];
                        float dz = p.Z - origF[j3 + 2];
                        float d2 = dx * dx + dy * dy + dz * dz;
                        if (d2 < bestDistSq)
                        {
                            bestDistSq = d2;
                            bestIdx = j;
                            if (d2 <= 1e-12f) break;
                        }
                    }

                    if (bestIdx >= 0)
                    {
                        int b3 = bestIdx * 3;
                        float deltaX = newF[b3] - origF[b3];
                        float deltaY = newF[b3 + 1] - origF[b3 + 1];
                        float deltaZ = newF[b3 + 2] - origF[b3 + 2];
                        v.Position = new Vector3(p.X + deltaX, p.Y + deltaY, p.Z + deltaZ);
                    }
                }
            }
        }
'''
_GR2_PATCHER_CS += '''
        var writer = new GR2Writer();
        var wType = writer.GetType();
        var flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.IgnoreCase;

        var fmtField = wType.GetField("Format", flags);
        if (fmtField != null && fmtField.FieldType.IsEnum)
        {
            object? origFmt = null;
            if (origMagic != null)
            {
                var mFmt = origMagic.GetType().GetField("format", flags) ?? origMagic.GetType().GetProperty("Format", flags) as MemberInfo;
                if (mFmt is FieldInfo fi) origFmt = fi.GetValue(origMagic);
                else if (mFmt is PropertyInfo pi) origFmt = pi.GetValue(origMagic);
            }
            if (origFmt != null)
            {
                fmtField.SetValue(writer, origFmt);
            }
            else
            {
                var le64 = Enum.GetNames(fmtField.FieldType).FirstOrDefault(n => n.Contains("LittleEndian64", StringComparison.OrdinalIgnoreCase));
                if (le64 != null)
                    fmtField.SetValue(writer, Enum.Parse(fmtField.FieldType, le64));
            }
        }

        var tagField = wType.GetField("VersionTag", flags);
        if (tagField != null && origHeader != null)
        {
            var hTag = origHeader.GetType().GetField("tag", flags) ?? origHeader.GetType().GetProperty("Tag", flags) as MemberInfo;
            object? tagVal = null;
            if (hTag is FieldInfo fi) tagVal = fi.GetValue(origHeader);
            else if (hTag is PropertyInfo pi) tagVal = pi.GetValue(origHeader);
            if (tagVal != null)
                tagField.SetValue(writer, Convert.ChangeType(tagVal, tagField.FieldType));
        }

        var altField = wType.GetField("AlternateMagic", flags);
        if (altField != null && origMagic != null)
        {
            var mAlt = origMagic.GetType().GetField("AlternateMagic", flags) ?? origMagic.GetType().GetProperty("AlternateMagic", flags) as MemberInfo;
            object? altVal = null;
            if (mAlt is FieldInfo fi) altVal = fi.GetValue(origMagic);
            else if (mAlt is PropertyInfo pi) altVal = pi.GetValue(origMagic);
            if (altVal != null)
                altField.SetValue(writer, altVal);
        }

        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(outGr2))!);
        byte[] outData = writer.Write(root);
        File.WriteAllBytes(outGr2, outData);
        return File.Exists(outGr2) ? 0 : 3;
    }
}
'''

# ==============================================================================
# ==================== ЧАСТЬ 5: СБОРКА И ЗАПУСК ПАТЧЕРА .GR2 ===================
# ==============================================================================
from xml.sax.saxutils import escape as xml_escape

def ensure_gr2_patcher_built():
    """
    Thread-safe builder for Tools/Gr2Patcher/Gr2Patcher.dll against LSLib.dll.
    Automatically rebuilds when _GR2_PATCHER_CS source hash changes.
    """
    global _PATCHER_BUILD_ATTEMPTED
    lslib_dll = find_lslib_dll()
    if not lslib_dll or not os.path.exists(lslib_dll):
        return None

    patcher_dir = get_gr2_patcher_dir()
    dll_out = os.path.join(patcher_dir, "Gr2Patcher.dll")
    rc_out = os.path.join(patcher_dir, "Gr2Patcher.runtimeconfig.json")
    hash_file = os.path.join(patcher_dir, "source.md5")
    cur_hash = hashlib.md5(_GR2_PATCHER_CS.encode("utf-8")).hexdigest()

    if os.path.exists(dll_out) and os.path.exists(rc_out) and os.path.exists(hash_file):
        try:
            with open(hash_file, "r", encoding="utf-8") as hf:
                if hf.read().strip() == cur_hash:
                    return dll_out
        except OSError:
            pass

    with _PATCHER_BUILD_LOCK:
        if os.path.exists(dll_out) and os.path.exists(rc_out) and os.path.exists(hash_file):
            try:
                with open(hash_file, "r", encoding="utf-8") as hf:
                    if hf.read().strip() == cur_hash:
                        return dll_out
            except OSError:
                pass

        if _PATCHER_BUILD_ATTEMPTED:
            return None
        _PATCHER_BUILD_ATTEMPTED = True

        shutil.rmtree(os.path.join(patcher_dir, "obj"), ignore_errors=True)
        os.makedirs(patcher_dir, exist_ok=True)

        cs_path = os.path.join(patcher_dir, "Program.cs")
        csproj_path = os.path.join(patcher_dir, "Gr2Patcher.csproj")

        lslib_dir = os.path.dirname(os.path.abspath(lslib_dll))
        opentk_ref = ""
        for cand_dll in os.listdir(lslib_dir):
            if cand_dll.lower().startswith("opentk.mathematics") and cand_dll.lower().endswith(".dll"):
                safe_asm = xml_escape(os.path.splitext(cand_dll)[0], {'"': "&quot;", "'": "&apos;"})
                safe_hint = xml_escape(os.path.join(lslib_dir, cand_dll))
                opentk_ref = f'<Reference Include="{safe_asm}"><HintPath>{safe_hint}</HintPath><Private>false</Private></Reference>'
                break

        safe_out_dir = xml_escape(patcher_dir)
        safe_lslib_hint = xml_escape(os.path.abspath(lslib_dll))

        csproj_xml = f'''<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <ImplicitUsings>disable</ImplicitUsings>
    <Nullable>enable</Nullable>
    <AppendTargetFrameworkToOutputPath>false</AppendTargetFrameworkToOutputPath>
    <OutputPath>{safe_out_dir}</OutputPath>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="Program.cs" />
    <Reference Include="LSLib">
      <HintPath>{safe_lslib_hint}</HintPath>
      <Private>false</Private>
    </Reference>
    {opentk_ref}
  </ItemGroup>
</Project>
'''
        with open(cs_path, "w", encoding="utf-8") as f:
            f.write(_GR2_PATCHER_CS)
        with open(csproj_path, "w", encoding="utf-8") as f:
            f.write(csproj_xml)

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            res = subprocess.run(
                ["dotnet", "build", csproj_path, "-c", "Release", "--no-incremental", "--nologo"],
                capture_output=True, text=True, creationflags=creationflags
            )
            if res.returncode == 0 and os.path.exists(dll_out):
                with open(hash_file, "w", encoding="utf-8") as hf:
                    hf.write(cur_hash)
                return dll_out
            else:
                print("[Gr2Patcher Build Failed]", res.stderr or res.stdout)
        except Exception as ex:
            print("[Gr2Patcher Build Exception]", ex)

    return None

def patch_gr2_vertices_direct(orig_gr2_path, out_gr2_path, orig_all_verts, morphed_all_verts):
    """
    Patches ONLY vertex positions directly inside the original .gr2 via LSLib.dll (64-bit LSMv3),
    preserving 100% of original BoneWeights, Cloth Physics, Body Masks, and ExportOrder.
    """
    patcher_dir = get_gr2_patcher_dir()
    os.makedirs(patcher_dir, exist_ok=True)

    lslib_dll = find_lslib_dll()
    patcher_dll = ensure_gr2_patcher_built()
    if not lslib_dll or not patcher_dll:
        return False

    patcher_g2 = os.path.join(patcher_dir, "Granny2.dll")
    if not os.path.exists(patcher_g2):
        divine_exe = find_divine_exe()
        ensure_granny2_dll(divine_exe, silent=True)

    tmp_orig = None
    tmp_new = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f1:
            tmp_orig = f1.name
            np.asarray(orig_all_verts, dtype=np.float32).tofile(f1)
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f2:
            tmp_new = f2.name
            np.asarray(morphed_all_verts, dtype=np.float32).tofile(f2)

        lslib_dir = os.path.dirname(os.path.abspath(lslib_dll))
        child_env = os.environ.copy()
        child_env["PATH"] = f"{patcher_dir};{lslib_dir};{child_env.get('PATH', '')}"

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["dotnet", patcher_dll, lslib_dll, orig_gr2_path, out_gr2_path, tmp_orig, tmp_new],
            cwd=patcher_dir,
            env=child_env,
            capture_output=True, text=True, creationflags=creationflags
        )
        if res.returncode == 0 and os.path.exists(out_gr2_path):
            return True
        err_txt = (res.stderr or res.stdout).strip()
        if "Granny2.dll" in err_txt:
            ensure_granny2_dll(find_divine_exe(), silent=False)
            res = subprocess.run(
                ["dotnet", patcher_dll, lslib_dll, orig_gr2_path, out_gr2_path, tmp_orig, tmp_new],
                cwd=patcher_dir,
                env=child_env,
                capture_output=True, text=True, creationflags=creationflags
            )
            if res.returncode == 0 and os.path.exists(out_gr2_path):
                return True
            err_txt = (res.stderr or res.stdout).strip()

        if err_txt:
            raise RuntimeError(f"Direct GR2 patch failed for '{os.path.basename(orig_gr2_path)}':\n{err_txt}")
    finally:
        for p in (tmp_orig, tmp_new):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    return False

# ==============================================================================
# ==================== ЧАСТЬ 6: DIVINE.EXE И КОНВЕРТАЦИЯ МОДЕЛЕЙ ===============
# ==============================================================================
from contextlib import contextmanager

def extract_lslib_zip(zip_path):
    """Extracts an ExportTool-*.zip archive into Tools/LSLib, verifies Divine.exe, and auto-copies Granny2.dll."""
    target_dir = get_lslib_dir()
    if os.path.isdir(target_dir):
        shutil.rmtree(target_dir, ignore_errors=True)
    os.makedirs(target_dir, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(target_dir)

    divine = find_divine_exe()
    if not divine:
        raise RuntimeError("Archive extracted, but Divine.exe was not found inside.")

    try:
        ensure_granny2_dll(divine, silent=True)
    except Exception:
        pass
    return divine

def _needs_safe_temp_path(path_str):
    """Returns True if path exceeds safe Windows MAX_PATH margin or contains special characters."""
    s = str(path_str)
    if len(s) >= 200:
        return True
    if any(ch in s for ch in ("&", "#", "%", "^", "(", ")", " ")):
        return True
    try:
        s.encode("ascii")
    except UnicodeEncodeError:
        return True
    return False

def run_divine_convert(src_path, dst_path, divine_exe=None, conform_gr2=None):
    """Converts between .gr2 and .dae using LSLib Divine.exe, staging files through clean ASCII Temp paths."""
    exe = divine_exe or find_divine_exe()
    if not exe or not os.path.exists(exe):
        raise FileNotFoundError("Divine.exe not found in Tools/LSLib. Please install LSLib first.")

    if not os.path.exists(src_path):
        raise FileNotFoundError(f"Source model file not found:\n{src_path}")

    dst_abs = os.path.abspath(dst_path)
    dst_parent = os.path.dirname(dst_abs)
    os.makedirs(dst_parent, exist_ok=True)

    in_fmt = os.path.splitext(src_path)[1].lstrip(".").lower()
    out_fmt = os.path.splitext(dst_abs)[1].lstrip(".").lower()

    tmp_src = None
    tmp_dst = None
    tmp_conf = None

    effective_src = os.path.abspath(src_path)
    effective_dst = dst_abs
    effective_conf = os.path.abspath(conform_gr2) if conform_gr2 else None

    try:
        if _needs_safe_temp_path(effective_src):
            fd, tmp_src = tempfile.mkstemp(suffix=f".{in_fmt}", prefix="bg3_in_")
            os.close(fd)
            shutil.copy2(effective_src, tmp_src)
            effective_src = tmp_src

        if _needs_safe_temp_path(effective_dst):
            fd, tmp_dst = tempfile.mkstemp(suffix=f".{out_fmt}", prefix="bg3_out_")
            os.close(fd)
            try:
                os.remove(tmp_dst)
            except OSError:
                pass
            effective_dst = tmp_dst

        use_conform = (
            out_fmt == "gr2"
            and effective_conf
            and os.path.exists(effective_conf)
            and effective_conf.lower().endswith(".gr2")
        )
        if use_conform and _needs_safe_temp_path(effective_conf):
            fd, tmp_conf = tempfile.mkstemp(suffix=".gr2", prefix="bg3_cnf_")
            os.close(fd)
            shutil.copy2(effective_conf, tmp_conf)
            effective_conf = tmp_conf

        cmd = [
            exe,
            "-g", "bg3",
            "-a", "convert-model",
            "-s", effective_src,
            "-d", effective_dst,
            "-i", in_fmt,
            "-o", out_fmt,
        ]
        if use_conform:
            cmd.extend(["--conform-path", effective_conf])

        divine_dir = os.path.dirname(os.path.abspath(exe))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(cmd, cwd=divine_dir, capture_output=True, text=True, creationflags=creationflags)

        if res.returncode != 0 or not os.path.exists(effective_dst):
            err = (res.stderr or res.stdout).strip()
            if "Granny2.dll" in err:
                ensure_granny2_dll(exe)
                res = subprocess.run(cmd, cwd=divine_dir, capture_output=True, text=True, creationflags=creationflags)

        if not os.path.exists(effective_dst) or os.path.getsize(effective_dst) == 0:
            err = (res.stderr or res.stdout).strip()
            if "install .NET" in err or "DOTNET" in err.upper():
                raise RuntimeError(
                    "Divine.exe requires Microsoft .NET 8.0 Desktop Runtime.\n"
                    "Please install .NET 8.0 Runtime from Microsoft and try again."
                )
            if not err and res.returncode == 0:
                raise NoPolygonMeshError(f"No polygon geometry exported by Divine.exe for '{os.path.basename(src_path)}'")
            raise RuntimeError(
                f"Divine.exe did not produce '{os.path.basename(dst_abs)}' (exit code {res.returncode}).\n"
                f"Source: {src_path}\n"
                f"Divine output:\n{err or '(empty output)'}"
            )

        if tmp_dst and os.path.exists(tmp_dst):
            os.makedirs(dst_parent, exist_ok=True)
            if os.path.exists(dst_abs):
                try:
                    os.remove(dst_abs)
                except OSError:
                    pass
            shutil.copy2(tmp_dst, dst_abs)

        if not os.path.exists(dst_abs) or os.path.getsize(dst_abs) == 0:
            raise FileNotFoundError(f"Failed to write converted file to:\n{dst_abs}")

        return dst_abs
    finally:
        for p in (tmp_src, tmp_dst, tmp_conf):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

def _enforce_dae_cache_limit(max_bytes=300 * 1024 * 1024):
    """Keeps Tools/dae_cache under max_bytes by deleting oldest cached outfit .dae files first."""
    cache_dir = get_dae_cache_dir()
    if not os.path.isdir(cache_dir):
        return

    total_size = 0
    outfit_files = []
    for root, _, files in os.walk(cache_dir):
        for f in files:
            if not f.lower().endswith(".dae"):
                continue
            fp = os.path.join(root, f)
            try:
                st = os.stat(fp)
                total_size += st.st_size
                rel = os.path.relpath(fp, cache_dir).lower()
                if not rel.startswith(("base_bodies", "morph_sliders", "morph_presets")):
                    outfit_files.append((st.st_atime, st.st_size, fp))
            except OSError:
                continue

    if total_size <= max_bytes:
        return

    outfit_files.sort(key=lambda x: x[0])
    for _, fsize, fp in outfit_files:
        if total_size <= max_bytes:
            break
        try:
            os.remove(fp)
            total_size -= fsize
        except OSError:
            pass

# ==============================================================================
# ==================== ЧАСТЬ 7: КЭШ DAE И ЗАГРУЗЧИК LSLIB ======================
# ==============================================================================
def _get_short_cached_dae_path(model_path):
    """Builds a short, collision-free path inside dae_cache to avoid Windows MAX_PATH (260 chars) limits."""
    app_dir = os.path.abspath(get_app_dir())
    abs_src = os.path.abspath(model_path)
    try:
        rel_path = os.path.relpath(abs_src, app_dir)
        if rel_path.startswith(".."):
            rel_path = abs_src
    except ValueError:
        rel_path = abs_src

    norm_key = rel_path.replace("\\", "/").lower()
    short_hash = hashlib.md5(norm_key.encode("utf-8")).hexdigest()[:10]
    stem = os.path.splitext(os.path.basename(abs_src))[0][:48]

    first_part = norm_key.split("/", 1)[0]
    if first_part in ("base_bodies", "morph_sliders", "morph_presets"):
        return os.path.join(get_dae_cache_dir(), first_part, f"{stem}_{short_hash}.dae")
    return os.path.join(get_dae_cache_dir(), f"{stem}_{short_hash}.dae")

def resolve_to_dae_path(model_path):
    """Returns a .dae path directly, or lazily converts a .gr2 file into dae_cache (auto-capped at 300 MB)."""
    if not model_path or not model_path.lower().endswith(".gr2"):
        return model_path

    abs_src = os.path.abspath(model_path)
    cached_dae = _get_short_cached_dae_path(abs_src)
    os.makedirs(os.path.dirname(cached_dae), exist_ok=True)

    if os.path.exists(cached_dae) and os.path.getsize(cached_dae) > 0:
        if os.path.getmtime(cached_dae) >= os.path.getmtime(abs_src):
            try:
                os.utime(cached_dae, None)
            except OSError:
                pass
            return cached_dae

    res_path = run_divine_convert(abs_src, cached_dae)
    if not res_path or not os.path.exists(res_path) or os.path.getsize(res_path) == 0:
        raise FileNotFoundError(
            f"Converted DAE file was not created:\nTarget: {cached_dae}\nSource: {abs_src}"
        )
    _enforce_dae_cache_limit()
    return res_path

@contextmanager
def temporary_dae_from_model(model_path):
    """
    Yields an existing .dae / cached .dae if present, or converts .gr2 to a temporary .dae
    in OS Temp and deletes it immediately on exit so dae_cache never bloats during batch export.
    """
    if not model_path or not model_path.lower().endswith(".gr2"):
        yield model_path
        return

    abs_src = os.path.abspath(model_path)
    cached_dae = _get_short_cached_dae_path(abs_src)
    if os.path.exists(cached_dae) and os.path.getsize(cached_dae) > 0 and os.path.getmtime(cached_dae) >= os.path.getmtime(abs_src):
        yield cached_dae
        return

    tmp_fd, tmp_dae = tempfile.mkstemp(suffix=".dae", prefix="bg3_morph_")
    os.close(tmp_fd)
    try:
        run_divine_convert(abs_src, tmp_dae)
        yield tmp_dae
    finally:
        if os.path.exists(tmp_dae):
            try:
                os.remove(tmp_dae)
            except OSError:
                pass

class LSLibDownloadThread(QThread):
    """Background worker to download and extract the latest LSLib release from GitHub."""
    progress = pyqtSignal(int, int)
    status = pyqtSignal(str)
    finished_ok = pyqtSignal(str)
    failed = pyqtSignal(str)

    def _find_asset_url(self):
        api_url = f"https://{_GH_API_HOST}/repos/{_LSLIB_REPO}/releases/latest"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BG3-Body-Morpher",
            "Accept": "application/vnd.github+json",
        }
        try:
            req = urllib.request.Request(api_url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            for asset in data.get("assets", []):
                name = asset.get("name", "")
                if name.lower().endswith(".zip") and ("exporttool" in name.lower() or "lslib" in name.lower()):
                    return asset.get("browser_download_url"), name
        except Exception:
            pass

        rel_url = f"https://{_GH_WEB_HOST}/{_LSLIB_REPO}/releases/latest"
        req_html = urllib.request.Request(
            rel_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        with urllib.request.urlopen(req_html, timeout=20) as resp:
            final_url = resp.geturl()
            html = resp.read().decode("utf-8", errors="replace")

        m = re.search(r'href=["\']([^"\']*(?:ExportTool|LSLib)[^"\']*\.zip)["\']', html, flags=re.IGNORECASE)
        if m:
            href = m.group(1)
            full_url = href if href.startswith("http") else f"https://{_GH_WEB_HOST}{href}"
            return full_url, os.path.basename(full_url)

        tag_m = re.search(r'/releases/tag/([^/?#]+)', final_url)
        if tag_m:
            tag = tag_m.group(1)
            fname = f"ExportTool-{tag}.zip"
            dl_url = f"https://{_GH_WEB_HOST}/{_LSLIB_REPO}/releases/download/{tag}/{fname}"
            return dl_url, fname

        raise RuntimeError(f"Could not locate ExportTool-*.zip on {rel_url}")

    def run(self):
        tmp_zip = None
        try:
            self.status.emit("Fetching latest LSLib release info from GitHub...")
            asset_url, asset_name = self._find_asset_url()

            self.status.emit(f"Downloading {asset_name}...")
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
                tmp_zip = tf.name

            dl_req = urllib.request.Request(
                asset_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            )
            with urllib.request.urlopen(dl_req, timeout=180) as resp:
                total = int(resp.headers.get("Content-Length", 0))
                downloaded = 0
                with open(tmp_zip, "wb") as out_f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        downloaded += len(chunk)
                        self.progress.emit(downloaded, total)

            self.status.emit("Extracting LSLib to Tools/LSLib...")
            divine = extract_lslib_zip(tmp_zip)
            self.finished_ok.emit(divine)
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if tmp_zip and os.path.exists(tmp_zip):
                try:
                    os.remove(tmp_zip)
                except OSError:
                    pass

# ==============================================================================
# ==================== ЧАСТЬ 8: ДИАЛОГИ И ПОИСК ПАПКИ BALDUR'S GATE 3 ==========
# ==============================================================================
class LSLibSetupDialog(QDialog):
    """Modal progress dialog for downloading LSLib."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Installing LSLib (Divine.exe)")
        self.setFixedSize(440, 140)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)

        layout = QVBoxLayout(self)
        self.lbl_status = QLabel("Connecting to GitHub...")
        layout.addWidget(self.lbl_status)

        self.pbar = QProgressBar()
        self.pbar.setRange(0, 0)
        layout.addWidget(self.pbar)

        self.divine_path = None
        self.error_msg = None

        self.worker = LSLibDownloadThread(self)
        self.worker.status.connect(self.lbl_status.setText)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_ok.connect(self._on_done)
        self.worker.failed.connect(self._on_error)
        self.worker.start()

    def _on_progress(self, downloaded, total):
        if total > 0:
            self.pbar.setRange(0, total)
            self.pbar.setValue(downloaded)

    def _on_done(self, path):
        self.divine_path = path
        self.accept()

    def _on_error(self, err):
        self.error_msg = err
        self.reject()

class CopyableErrorDialog(QDialog):
    """Modal error dialog with selectable/copyable text and a Copy button."""

    def __init__(self, title, message, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(640, 380)
        self.setModal(True)

        layout = QVBoxLayout(self)

        lbl_hint = QLabel("Error details (select text or click 'Copy to Clipboard'):")
        lbl_hint.setStyleSheet("font-weight: bold;")
        layout.addWidget(lbl_hint)

        self.text_box = QTextEdit()
        self.text_box.setReadOnly(True)
        self.text_box.setPlainText(str(message))
        self.text_box.setStyleSheet("font-family: Consolas, monospace; font-size: 11px;")
        layout.addWidget(self.text_box, stretch=1)

        btn_row = QHBoxLayout()
        btn_copy = QPushButton("Copy to Clipboard")
        btn_copy.setMinimumHeight(30)
        btn_copy.clicked.connect(self._copy_text)

        btn_close = QPushButton("OK")
        btn_close.setMinimumHeight(30)
        btn_close.setStyleSheet("font-weight: bold; background-color: #3a7ebf; color: white;")
        btn_close.clicked.connect(self.accept)

        btn_row.addWidget(btn_copy)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

    def _copy_text(self):
        QApplication.clipboard().setText(self.text_box.toPlainText())

def show_copyable_error(parent, title, message):
    """Displays an error message in a scrollable, copyable dialog."""
    dlg = CopyableErrorDialog(title, str(message), parent)
    dlg.exec_()

def _get_settings_path():
    return os.path.join(get_app_dir(), "Tools", "settings.json")

def _load_app_settings():
    p = _get_settings_path()
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def _save_app_settings(data):
    p = _get_settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

def _is_valid_bg3_dir(folder):
    if not folder or not os.path.isdir(folder):
        return False
    bin_dir = os.path.join(folder, "bin")
    data_dir = os.path.join(folder, "Data")
    has_exe = os.path.exists(os.path.join(bin_dir, "bg3.exe")) or os.path.exists(os.path.join(bin_dir, "bg3_dx11.exe"))
    return os.path.isdir(data_dir) and (has_exe or os.path.isdir(bin_dir))

def resolve_bg3_game_dir(parent=None):
    """Finds and caches the root Baldur's Gate 3 installation directory (containing Data and bin)."""
    settings = _load_app_settings()
    saved_dir = settings.get("bg3_game_dir", "")
    if _is_valid_bg3_dir(saved_dir):
        return saved_dir

    candidates = []
    try:
        import winreg
        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 1086940", "InstallLocation"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games\1456460669", "path"),
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        ]
        for hive, subkey, val_name in reg_paths:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, val_name)
                    if not val:
                        continue
                    val = os.path.normpath(val)
                    candidates.append(val)
                    candidates.append(os.path.join(val, "steamapps", "common", "Baldurs Gate 3"))
                    vdf_path = os.path.join(val, "steamapps", "libraryfolders.vdf")
                    if os.path.exists(vdf_path):
                        with open(vdf_path, "r", encoding="utf-8", errors="ignore") as vf:
                            for lib_dir in re.findall(r'"path"\s+"([^"]+)"', vf.read()):
                                clean_lib = os.path.normpath(lib_dir.replace("\\\\", "\\"))
                                candidates.append(os.path.join(clean_lib, "steamapps", "common", "Baldurs Gate 3"))
            except OSError:
                continue
    except Exception:
        pass

    rel_paths = [
        os.path.join("SteamLibrary", "steamapps", "common", "Baldurs Gate 3"),
        os.path.join("Program Files (x86)", "Steam", "steamapps", "common", "Baldurs Gate 3"),
        os.path.join("Program Files", "Steam", "steamapps", "common", "Baldurs Gate 3"),
        os.path.join("Games", "Baldurs Gate 3"),
        os.path.join("GOG Games", "Baldurs Gate 3"),
        os.path.join("Program Files (x86)", "GOG Galaxy", "Games", "Baldurs Gate 3"),
        "Baldurs Gate 3",
    ]
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        drive = f"{letter}:\\"
        if os.path.exists(drive):
            for rp in rel_paths:
                candidates.append(os.path.join(drive, rp))

    for cand in candidates:
        if _is_valid_bg3_dir(cand):
            settings["bg3_game_dir"] = cand
            _save_app_settings(settings)
            return cand

    if QApplication.instance() is not None:
        QMessageBox.information(
            parent,
            "Select Baldur's Gate 3 Folder",
            "Could not automatically locate your Baldur's Gate 3 installation folder.\n\n"
            "Please select the root game folder (the one containing 'bin' and 'Data')."
        )
        chosen = QFileDialog.getExistingDirectory(parent, "Select Baldur's Gate 3 Root Folder")
        if chosen:
            if os.path.basename(chosen).lower() in ("data", "bin"):
                chosen = os.path.dirname(chosen)
            if _is_valid_bg3_dir(chosen):
                settings["bg3_game_dir"] = chosen
                _save_app_settings(settings)
                return chosen
            QMessageBox.warning(
                parent,
                "Invalid Game Folder",
                "The selected folder does not appear to be a valid Baldur's Gate 3 root folder (missing 'Data' or 'bin')."
            )
    return None

# ==============================================================================
# ==================== ЧАСТЬ 9: ДОКУМЕНТАЦИЯ ПОЛЬЗОВАТЕЛЯ (РАЗДЕЛЫ 1–2) ========
# ==============================================================================
_INFO_DOC_HTML = (
    f'<div style="font-family: \'Segoe UI\', Arial, sans-serif; font-size: 12px; color: #222222; line-height: 1.45;">'
    f'<h2 style="margin-top: 0; color: #1b5e91;">BG3 Body &amp; Outfit Morpher ({program_version})</h2>'
    f'<p><b>Author:</b> {program_author}<br>'
    f'<b>Purpose:</b> Interactive character body morphing and automatic outfit/armor fitting tool for '
    f'<b>Baldur\'s Gate 3</b>, preserving <i>Cloth Physics</i>, <i>Body Masks</i>, and all <i>LOD</i> levels.</p><hr>'
    f'<h3 style="color: #1b5e91;">1. System Requirements &amp; Dependencies</h3><ul>'
    f'<li><b>OS:</b> Windows 10 / 11 (64-bit).</li>'
    f'<li><b>Runtime:</b> <b>Microsoft .NET 8.0 Desktop Runtime</b> (required for <code>Divine.exe</code> and the direct <code>.gr2</code> vertex patcher).</li>'
    f'<li><b>BG3 / LSLib Libraries:</b><ul>'
    f'<li><b>LSLib</b> (<code>Divine.exe</code> and <code>LSLib.dll</code>) — downloaded and installed automatically by the application.</li>'
    f'<li><b>Granny2.dll</b> — copied automatically from your installed Baldur\'s Gate 3 <code>bin</code> folder (can also be selected manually if needed).</li>'
    f'</ul></li></ul>'
    f'<h3 style="color: #1b5e91;">2. Installation &amp; Folder Structure</h3><ol>'
    f'<li>Extract the application into any convenient folder (preferably without non-ASCII characters or special symbols in the path).</li>'
    f'<li>On first launch, the program will prompt to automatically download the latest <b>LSLib</b> release from GitHub into <code>Tools\\LSLib</code>:<ul>'
    f'<li>Click <b>Yes</b> and wait for the download to finish.</li>'
    f'<li>If there is no internet connection or GitHub is unreachable, you can manually select a downloaded <code>ExportTool-*.zip</code> archive from disk.</li>'
    f'<li>The status button at the top of the control panel will change to <b>LSLib: Ready ✓</b>.</li></ul></li>'
    f'<li>Ensure the following working directories exist in the root folder:</li></ol>'
    f'<pre style="background-color: #f4f6f8; border: 1px solid #d0d7de; padding: 8px; font-family: Consolas, monospace; font-size: 11px;">'
    f'BG3_Body_Morpher/\n'
    f'├── BG3_Morpher.exe\n'
    f'├── Base_Bodies/        # Reference base bodies (.gr2) containing \'NKD_Body\' in the filename\n'
    f'├── Morph_Sliders/      # Morph target meshes (.gr2) matching the race/gender prefix (up to 2nd "_")\n'
    f'├── Morph_Presets/      # Saved body presets (.gr2 + .json)\n'
    f'├── Base_Outfit/        # Source outfits and armor (.gr2) to be fitted\n'
    f'├── Morphed_Outfit/     # Local output folder for morphed outfits\n'
    f'└── Tools/              # Internal utilities (LSLib, Gr2Patcher, settings.json)</pre>'
)

# ==============================================================================
# ==================== ЧАСТЬ 10: ДОКУМЕНТАЦИЯ ПОЛЬЗОВАТЕЛЯ (РАЗДЕЛ 3) ==========
# ==============================================================================
_INFO_DOC_HTML += (
    '<h3 style="color: #1b5e91;">3. File Preparation (Naming Rules)</h3>'
    '<p>The tool links bodies, sliders, presets, and outfits using strict naming prefixes '
    '(matched up to and including the second underscore <code>_</code>):</p><ol>'
    '<li><b>Base Bodies (<code>Base_Bodies</code>):</b><ul>'
    '<li>Filename must contain <code>NKD_Body</code> (e.g., <code>Large_F_NKD_Body_A.gr2</code>, <code>DWR_M_NKD_Body_A.gr2</code>).</li>'
    '<li>The prefix up to and including the <b>second underscore (<code>_</code>)</b> defines race/body group '
    '(e.g., <code>Large_F_</code>, <code>Common_F_</code>, <code>DWR_F_</code>).</li></ul></li>'
    '<li><b>Morph Sliders (<code>Morph_Sliders</code>):</b><ul>'
    '<li>File format: <code>.gr2</code>.</li>'
    '<li>Filename <b>must</b> start with the exact same prefix up to the <b>second underscore (<code>_</code>)</b> '
    'as the base body (e.g., <code>Large_F_Breast_Size.gr2</code>, <code>Common_M_Waist_Slim.gr2</code>).</li></ul></li>'
    '<li><b>Outfits (<code>Base_Outfit</code>):</b><ul>'
    '<li>Any nested subfolder hierarchy is supported.</li>'
    '<li>Filename must match the race/gender prefix up to the <b>second underscore (<code>_</code>)</b>, '
    'or belong to the active master body group (<code>Large_M_</code>, <code>Large_F_</code>, <code>Common_M_</code>, <code>Common_F_</code>).</li>'
    '<li><b>Important for direct game export:</b> If you place unpacked game files preserving the '
    '<code>Base_Outfit\\Data\\Generated\\...</code> folder tree, the game export buttons will automatically mirror '
    'that exact path inside your Baldur\'s Gate 3 <code>Data</code> folder while keeping original outfit filenames intact.</li></ul></li></ol>'
)

# ==============================================================================
# ==================== ЧАСТЬ 11: ДОКУМЕНТАЦИЯ ПОЛЬЗОВАТЕЛЯ (РАЗДЕЛ 4, ШАГИ 1–3)
# ==============================================================================
_INFO_DOC_HTML += (
    '<h3 style="color: #1b5e91;">4. User Guide</h3>'
    '<h4>Step 1. Selecting a Body &amp; Adjusting Proportions</h4><ol>'
    '<li>Select a base body from <code>Base_Bodies</code> in the <b>Reference Body</b> dropdown.</li>'
    '<li>All matching morph sliders for that race and gender will automatically load in the center panel.</li>'
    '<li>Adjust the body shape using the sliders (range <b>-25%</b> to <b>+100%</b>) or enter exact values manually '
    'in the spinbox on the right (range <b>-200%</b> to <b>+200%</b>).<br>'
    '<i>Tip:</i> Hovering over a slider card highlights the affected region in bright green on the 3D model (influence heatmap).</li></ol>'
    '<h4>Step 2. Saving &amp; Loading Body Presets (Save Preset)</h4><ol>'
    '<li>Once satisfied with the body shape, click <b>Save Preset</b>.</li>'
    '<li>Enter a custom preset name (e.g., <code>Athletic</code>).</li>'
    '<li>The program saves a pair of files into <code>Morph_Presets</code>:<ul>'
    '<li><code>&lt;Body_Name&gt;_PRESET_&lt;Your_Name&gt;.gr2</code> — complete morphed body mesh with all LODs.</li>'
    '<li><code>&lt;Body_Name&gt;_PRESET_&lt;Your_Name&gt;.json</code> — slider positions and outfit axis correction settings.</li></ul></li>'
    '<li>The saved preset becomes immediately available in the <b>Body Preset</b> dropdown (below Reference Body). '
    'To return to the unmodified base body, select <b>None (Base body)</b>.</li></ol>'
    '<h4>Step 3. Previewing &amp; Fitting Outfits (Base_Outfit)</h4><ol>'
    '<li>Select an outfit or armor piece from the <b>Outfit</b> dropdown (to the right of Reference Body).</li>'
    '<li>The outfit automatically binds to the active body/preset and conforms to its shape.</li>'
    '<li>When <b>Show Body Under Outfit</b> is checked, the reference body is rendered underneath the outfit.</li></ol>'
)
# ==============================================================================
# ==================== ЧАСТЬ 12: ДОКУМЕНТАЦИЯ ПОЛЬЗОВАТЕЛЯ (РАЗДЕЛ 4, ШАГ 4) ===
# ==============================================================================
_INFO_DOC_HTML += (
    '<h4>Step 4. Fine-Tuning Sliders &amp; Axis Correction</h4>'
    '<p>If slight body clipping through tight or complex armor occurs after transferring a morph, '
    'use the built-in <b>Axis Correction (Shift / Scale)</b> drawer inside the corresponding morph card:</p>'
    '<div style="background-color: #fff8e6; border-left: 4px solid #e67e22; padding: 8px 10px; margin: 6px 0;">'
    '<b>IMPORTANT!</b> In the vast majority of cases, manual axis correction is <b>not required</b>. '
    'Small skin poke-through visible in this preview window will not appear in-game due to how the BG3 engine works: '
    'the base character body is split into separate submeshes (hands, feet, calves, thighs, etc.), '
    'and the game automatically hides body regions covered by equipped gear. Manual correction is typically only needed at extreme slider values.</div><ol>'
    '<li>Click <b>▶ Axis Correction (Shift / Scale)</b> at the bottom of a morph card to expand the fine-tuning controls.</li>'
    '<li><b>Shift (Cloth offset, 2.0 mm step):</b><ul><li><b>-Y / +Y</b> and <b>-Z / +Z</b> — shifts outfit vertices '
    'within the morph\'s influence zone forward/backward or up/down without deforming the body itself.</li></ul></li>'
    '<li><b>Scale (Cloth stretch / shrink, 5% step):</b><ul>'
    '<li><b>-SX / +SX</b> — narrows or widens along width (X axis).</li>'
    '<li><b>-SY / +SY</b> — compresses or stretches along the Y axis.</li>'
    '<li><b>-SZ / +SZ</b> — compresses or stretches along the Z axis.</li></ul></li>'
    '<li><b>3D Axis Guide Arrows:</b> Hovering over any shift or scale button displays color-coded 3D arrows '
    'in front of the character\'s chest (Red — X, Green — Y, Blue — Z) indicating the transformation direction.</li>'
    '<li><b>How Axis Correction Behaves:</b><ul>'
    '<li>Correction strength scales proportionally with the slider\'s current percentage (at <code>0%</code>, no correction is applied).</li>'
    '<li><b>Axis Correction</b> buttons affect <b>only the outfit</b> and never distort the body mesh.</li>'
    '<li><code>Shift</code> and <code>Scale</code> settings are saved into the preset\'s <code>.json</code> file '
    'when clicking <b>Save Preset</b> and are automatically applied during batch outfit exports.</li></ul></li>'
    '<li>Use <b>Reset Axis</b> to reset only shift/scale for a morph, or <b>Reset slider</b> to reset the entire morph back to <code>0%</code>.</li></ol>'
)
# ==============================================================================
# ==================== ЧАСТЬ 13: ДОКУМЕНТАЦИЯ ПОЛЬЗОВАТЕЛЯ (РАЗДЕЛЫ 5–6) =======
# ==============================================================================
_INFO_DOC_HTML += (
    '<h3 style="color: #1b5e91;">5. Camera &amp; 3D Viewport Controls</h3><ul>'
    '<li><b>Dual Viewports:</b> The left viewport displays the unmodified base mesh (<b>Original Model</b>), '
    'and the right viewport displays the live morphed result (<b>Morphed Model</b>). Collapse the left viewport anytime with <b>◀ Hide Base View</b>.</li>'
    '<li><b>Orbit / Pan / Zoom:</b> Left-click drag to orbit, Middle-click drag (or Shift + Left-click) to pan, Mouse wheel to zoom.</li>'
    '<li><b>Bottom-Right 3D Axis Gizmo:</b><ul>'
    '<li><b>Click an axis arrow (X, Y, Z):</b> Snaps the camera strictly along that axis; '
    'clicking the same arrow again flips the view 180° (front/back, left/right, top/bottom).</li>'
    '<li><b>Drag the colored arcs between axes:</b> Smoothly rotates the camera around that specific world axis.</li>'
    '<li><b>Hide Gizmo</b> toggles the gizmo visibility; <b>Reset Camera</b> restores the default front T-pose view.</li></ul></li>'
    '<li><b>Show Wireframe:</b> Toggles polygon mesh edges on both models to inspect topology density.</li></ul>'
    '<h3 style="color: #1b5e91;">6. Exporting Outfits &amp; Cleaning Game Folders</h3>'
    '<p>Six action buttons at the bottom of the panel manage exporting and cleanup:</p><ol>'
    '<li><b>Save this outfit to the game folders</b> <i>(green, single export to game)</i>:<ul>'
    '<li>Exports the currently loaded outfit directly into your Baldur\'s Gate 3 <code>Data</code> folder '
    'while preserving its subfolder hierarchy (when loaded from <code>Base_Outfit\\Data\\...</code>).</li>'
    '<li>If the outfit is outside <code>Base_Outfit\\Data</code>, you will be prompted to choose a destination folder or send it to <code>Morphed_Outfit</code>.</li></ul></li>'
    '<li><b>Save to Morphed_Outfit</b> <i>(blue, single local export)</i>:<ul>'
    '<li>Saves the current <code>.gr2</code> file into the local <code>Morphed_Outfit</code> folder (convenient for packing into a <code>.pak</code> via BG3 Modder\'s Multitool).</li></ul></li>'
    '<li><b>Save all for this body to game</b> <i>(green, single-body batch export)</i>:<ul>'
    '<li>Finds all outfits in <code>Base_Outfit</code> matching the active body (or its master body group), '
    'applies the active preset and all slider / <code>Axis Correction</code> settings, and exports them directly into the game\'s <code>Data</code> folder.</li></ul></li>'
    '<li><b>Save all to Morphed_Outfit</b> <i>(blue, single-body local batch export)</i>:<ul>'
    '<li>Batch-processes all matching outfits for the active body and saves the resulting <code>.gr2</code> files into <code>Morphed_Outfit</code>.</li></ul></li>'
    '<li><b>Save all for all bodies to game</b> <i>(dark green, multi-body batch export)</i>:<ul>'
    '<li>Opens a setup dialog where you can assign a saved preset from <code>Morph_Presets</code> to each body type in <code>Base_Bodies</code>.</li>'
    '<li>Body types left unselected (or without presets) are skipped. All selected body types are batch-morphed into your Baldur\'s Gate 3 <code>Data</code> folders in one run.</li></ul></li>'
    '<li><b>Clean game folders</b> <i>(red, cleanup utility)</i>:<ul>'
    '<li>Scans your game\'s <code>Data</code> subfolders corresponding to <code>Base_Outfit\\Data\\...</code> for morphed <code>.gr2</code> files, '
    'lets you select which body types to remove via checkboxes, and deletes them.</li>'
    '<li>Once removed, Baldur\'s Gate 3 automatically reverts those outfits back to their original native game models.</li></ul></li></ol>'
)
# ==============================================================================
# ==================== ЧАСТЬ 14: ДОКУМЕНТАЦИЯ (РАЗДЕЛЫ 7–9) И InfoDialog =======
# ==============================================================================
_INFO_DOC_HTML += (
    '<h3 style="color: #1b5e91;">7. Creating Your Own Custom Sliders</h3>'
    '<p>Users can easily create and add custom morph sliders for any body type:</p><ol>'
    '<li>Take the unmodified base body file (<code>.gr2</code>) from <code>Base_Bodies</code> (for example, <code>Large_F_NKD_Body_A.gr2</code>) '
    'and import it into <b>Blender</b> using the BG3/LSLib GR2 importer add-on.</li>'
    '<li>Sculpt or move vertices in <b>Edit Mode</b> or <b>Sculpt Mode</b> to create the desired shape (e.g., wider hips, larger chest, muscular arms).<br>'
    '<i>Important:</i> Do <b>not</b> add or delete vertices/faces, do not apply modifiers that change vertex count, and do not alter UV maps or armature/skeleton hierarchy.</li>'
    '<li>Export the modified mesh back to <code>.gr2</code> using the original body file as the conform target.</li>'
    '<li>Name the file starting with the exact same prefix up to the second underscore (e.g., <code>Large_F_My_Custom_Slider.gr2</code>) and place it inside the <code>Morph_Sliders</code> folder.</li>'
    '<li>Restart the program (or re-select the Reference Body) — your custom slider will appear automatically in the list!</li></ol>'
    '<h3 style="color: #1b5e91;">8. Known Issues</h3><ol>'
    '<li><b>Body &amp; gear clipping through cloth-physics outfits (capes, skirts, robes, etc.):</b><br>'
    'This is a limitation of the game\'s physics engine. Cloth simulation simply pulls fabric straight down by gravity; it has no collision detection and cannot push away from obstacles.<br>'
    '<i>Tip:</i> Try shaping body proportions so hanging fabric does not meet vertical obstacles below its anchor point — for example, '
    'keep the waist and lower abdomen (where most cloth physics starts) not significantly narrower than the hips/body proportions directly underneath them.</li></ol>'
    '<h3 style="color: #1b5e91;">9. Shared-Equipment Body Groups &amp; Master Bodies</h3>'
    '<p>In <b>Baldur\'s Gate 3</b>, there are around 20 distinct race and body-type presets, yet many humanoid races do not have separate armor meshes of their own. '
    'Instead, the game\'s visual banks point multiple races (Humans, Elves, Drow, Tieflings, and Half-Orcs) to the exact same shared <code>.gr2</code> equipment files (typically prefixed with <code>HUM_</code>).</p>'
    '<p>If each race were morphed independently with different slider values, only one version of a shared <code>.gr2</code> file could exist on disk, causing severe body clipping on the other races sharing that gear. '
    'To solve this cleanly without breaking game compatibility or requiring complex <code>.lsf</code>/<code>.pak</code> overrides, this tool uses unified <b>Master Bodies</b> (based on human body topology) that drive all outfits across their respective shared groups:</p><ul>'
    '<li><b><code>Large_M_</code></b> (Master Body &amp; Sliders) &rarr; morphs outfits with prefixes <code>HUM_MS_</code>, <code>TIF_MS_</code>, <code>HRC_M_</code></li>'
    '<li><b><code>Large_F_</code></b> (Master Body &amp; Sliders) &rarr; morphs outfits with prefixes <code>HUM_FS_</code>, <code>TIF_FS_</code>, <code>HRC_F_</code></li>'
    '<li><b><code>Common_M_</code></b> (Master Body &amp; Sliders) &rarr; morphs outfits with prefixes <code>HUM_M_</code>, <code>TIF_M_</code></li>'
    '<li><b><code>Common_F_</code></b> (Master Body &amp; Sliders) &rarr; morphs outfits with prefixes <code>HUM_F_</code>, <code>TIF_F_</code></li></ul>'
    '<p>All exported outfit files retain their original game filenames and folder paths so they work seamlessly in-game.</p>'
    '<hr><div style="background-color: #eef6fc; border: 1px solid #b8d4ea; border-radius: 6px; padding: 10px 12px; margin-top: 8px; text-align: center;">'
    '<b>Enjoying BG3 Body &amp; Outfit Morpher?</b><br>'
    'If you find this tool useful and want to support future updates and development, you can support the author on Boosty:<br>'
    '<a href="https://boosty.to/riko464" style="color: #1b5e91; font-weight: bold; font-size: 13px;">https://boosty.to/riko464</a>'
    '</div></div>'
)

class InfoDialog(QDialog):
    """Modal documentation & user guide window with clickable Boosty link."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Documentation — BG3 Body & Outfit Morpher {program_version}")
        self.resize(780, 640)
        self.setModal(True)

        layout = QVBoxLayout(self)
        from PyQt5.QtWidgets import QTextBrowser
        browser = QTextBrowser()
        browser.setOpenExternalLinks(True)
        browser.setHtml(_INFO_DOC_HTML)
        layout.addWidget(browser, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.setMinimumHeight(30)
        btn_close.setMinimumWidth(100)
        btn_close.setStyleSheet("font-weight: bold; background-color: #3a7ebf; color: white;")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

# ==============================================================================
# ==================== ЧАСТЬ 15: АНАЛИЗ LOD-СТРУКТУРЫ DAE ======================
# ==============================================================================
def analyze_dae_lods(root, ns, prefix):
    """
    Separates primary meshes from LOD copies for both bodies and multi-part outfits:
    - Keeps all distinct outfit parts (different names or similar vertex counts).
    - Marks explicit _LOD1+ / <LOD>1+ meshes AND duplicate-named lower-poly copies as LODs.
    """
    geom_node_info = {}
    for node in root.findall(f'.//{prefix}node', ns):
        inst_geom = node.find(f'{prefix}instance_geometry', ns)
        if inst_geom is not None:
            g_url = inst_geom.attrib.get('url', '').lstrip('#')
            if g_url:
                n_name = node.attrib.get('name') or node.attrib.get('id') or g_url
                n_lod = None
                for el in node.iter():
                    tag_local = el.tag.split('}')[-1].lower()
                    if tag_local in ('lod', 'lodlevel') and el.text and el.text.strip().isdigit():
                        n_lod = int(el.text.strip())
                        break
                geom_node_info[g_url] = (n_name, n_lod)

    geometries = root.findall(f'.//{prefix}geometry', ns)
    raw_items = []
    groups = {}

    for idx, geom in enumerate(geometries):
        g_id = geom.attrib.get('id', f'geom_{idx}')
        node_name, node_lod = geom_node_info.get(g_id, (None, None))
        g_name = node_name or geom.attrib.get('name') or g_id

        vert_count = 0
        mesh_el = geom.find(f'{prefix}mesh', ns)
        if mesh_el is not None:
            for src in mesh_el.findall(f'{prefix}source', ns):
                fa = src.find(f'{prefix}float_array', ns)
                if fa is not None and fa.text:
                    vert_count = len(fa.text.split()) // 3
                    break

        geom_lod = node_lod
        if geom_lod is None:
            for el in geom.iter():
                tag_local = el.tag.split('}')[-1].lower()
                if tag_local in ('lod', 'lodlevel') and el.text and el.text.strip().isdigit():
                    geom_lod = int(el.text.strip())
                    break

        base_key, explicit_lod = _split_lod_name(g_name)
        item = {
            'geom_index': idx,
            'geom_id': g_id,
            'name': g_name,
            'base_key': base_key.lower(),
            'explicit_lod': explicit_lod,
            'geom_lod': geom_lod,
            'vert_count': vert_count,
            'order_rank': 0,
            'lod_level': 0,
        }
        raw_items.append(item)
        groups.setdefault(item['base_key'], []).append(item)

    for b_key, grp in groups.items():
        max_verts = max((it['vert_count'] for it in grp), default=0)
        for it in grp:
            if it['explicit_lod'] is not None:
                rank = it['explicit_lod']
            elif it['geom_lod'] is not None and it['geom_lod'] > 0:
                rank = it['geom_lod']
            elif len(grp) > 1 and max_verts > 0 and it['vert_count'] < int(max_verts * 0.90):
                rank = 1
            else:
                rank = 0

            it['order_rank'] = rank
            it['lod_level'] = rank

    return {it['geom_index']: it for it in raw_items}

# ==============================================================================
# ==================== ЧАСТЬ 16: ПАРСИНГ ГЕОМЕТРИИ И UV-КООРДИНАТ ==============
# ==============================================================================
class NoPolygonMeshError(ValueError):
    """Raised when a .gr2 / .dae contains only skeleton bones or collision proxies without polygon triangles."""
    pass

def parse_dae_data(filepath, return_uvs=False):
    """
    Extracts vertices, polygons, and optionally per-vertex UVs from COLLADA (.dae).
    """
    if not filepath or not os.path.exists(filepath):
        raise FileNotFoundError(
            f"DAE file not found for parsing:\n{filepath}\n\n"
            f"Check that LSLib (Divine.exe) and Granny2.dll are installed and accessible."
        )

    tree = ET.parse(filepath)
    root = tree.getroot()
    uri = root.tag.split('}')[0].strip('{') if '}' in root.tag else ''
    ns = {'c': uri} if uri else {}
    prefix = 'c:' if uri else ''

    lod_map = analyze_dae_lods(root, ns, prefix)

    all_verts, render_verts, render_faces = [], [], []
    all_uvs, render_uvs = [], []
    all_vert_offset = 0
    render_vert_offset = 0
    geom_vert_ranges = []

    for g_idx, geom in enumerate(root.findall(f'.//{prefix}geometry', ns)):
        mesh_el = geom.find(f'{prefix}mesh', ns)
        if mesh_el is None:
            continue

        sources = {}
        for src in mesh_el.findall(f'{prefix}source', ns):
            float_arr = src.find(f'{prefix}float_array', ns)
            if float_arr is not None and float_arr.text:
                sources[src.attrib['id']] = np.fromstring(float_arr.text, sep=' ')

        vertices_el = mesh_el.find(f'{prefix}vertices', ns)
        if vertices_el is None:
            continue

        pos_id = next(
            (inp.attrib['source'].lstrip('#') for inp in vertices_el.findall(f'{prefix}input', ns)
             if inp.attrib.get('semantic') == 'POSITION'), None
        )
        if not pos_id or pos_id not in sources:
            continue

        verts = sources[pos_id].reshape(-1, 3)
        uvs = np.zeros((len(verts), 2), dtype=np.float64)
        is_primary = (lod_map.get(g_idx, {}).get('order_rank', 0) == 0)

        prims = mesh_el.findall(f'{prefix}triangles', ns) + mesh_el.findall(f'{prefix}polylist', ns)
        for prim in prims:
            inputs = prim.findall(f'{prefix}input', ns)
            stride = max(int(inp.attrib.get('offset', 0)) for inp in inputs) + 1
            v_off = next((int(inp.attrib.get('offset', 0)) for inp in inputs if inp.attrib.get('semantic') == 'VERTEX'), 0)
            uv_inp = next((inp for inp in inputs if inp.attrib.get('semantic') == 'TEXCOORD'), None)
            p_el = prim.find(f'{prefix}p', ns)
            if p_el is not None and p_el.text:
                indices = np.fromstring(p_el.text, dtype=int, sep=' ')
                v_idx = indices[v_off::stride]
                if uv_inp is not None:
                    uv_src_id = uv_inp.attrib.get('source', '').lstrip('#')
                    uv_off = int(uv_inp.attrib.get('offset', 0))
                    if uv_src_id in sources:
                        uv_arr = sources[uv_src_id].reshape(-1, 2)
                        uv_idx = indices[uv_off::stride]
                        valid_m = (v_idx < len(uvs)) & (uv_idx < len(uv_arr))
                        uvs[v_idx[valid_m]] = uv_arr[uv_idx[valid_m]]

                if is_primary:
                    tris = v_idx.reshape(-1, 3) + render_vert_offset
                    render_faces.append(np.hstack([np.full((len(tris), 1), 3), tris]))

        all_verts.append(verts)
        all_uvs.append(uvs)
        geom_vert_ranges.append((all_vert_offset, all_vert_offset + len(verts), is_primary))
        all_vert_offset += len(verts)

        if is_primary:
            render_verts.append(verts)
            render_uvs.append(uvs)
            render_vert_offset += len(verts)

    if not render_verts or not render_faces:
        raise NoPolygonMeshError(f"No polygon geometry in {os.path.basename(filepath)} (skeleton/proxy file)")

    if return_uvs:
        return (
            np.vstack(render_verts), np.vstack(render_faces),
            np.vstack(all_verts), geom_vert_ranges,
            np.vstack(render_uvs), np.vstack(all_uvs)
        )
    return np.vstack(render_verts), np.vstack(render_faces), np.vstack(all_verts), geom_vert_ranges

def parse_dae_primary_submeshes(filepath):
    """Returns a list of primary (LOD0) submeshes {'start', 'end', 'faces'} for body-masking under outfits."""
    if not filepath or not os.path.exists(filepath):
        return []

    tree = ET.parse(filepath)
    root = tree.getroot()
    uri = root.tag.split('}')[0].strip('{') if '}' in root.tag else ''
    ns = {'c': uri} if uri else {}
    prefix = 'c:' if uri else ''

    lod_map = analyze_dae_lods(root, ns, prefix)
    submeshes = []
    render_offset = 0

    for g_idx, geom in enumerate(root.findall(f'.//{prefix}geometry', ns)):
        mesh_el = geom.find(f'{prefix}mesh', ns)
        if mesh_el is None:
            continue
        is_primary = (lod_map.get(g_idx, {}).get('order_rank', 0) == 0)
        if not is_primary:
            continue

        sources = {}
        for src in mesh_el.findall(f'{prefix}source', ns):
            fa = src.find(f'{prefix}float_array', ns)
            if fa is not None and fa.text:
                sources[src.attrib['id']] = np.fromstring(fa.text, sep=' ')

        vertices_el = mesh_el.find(f'{prefix}vertices', ns)
        if vertices_el is None:
            continue
        pos_id = next(
            (inp.attrib['source'].lstrip('#') for inp in vertices_el.findall(f'{prefix}input', ns)
             if inp.attrib.get('semantic') == 'POSITION'), None
        )
        if not pos_id or pos_id not in sources:
            continue

        v_count = len(sources[pos_id]) // 3
        sm_faces = []
        prims = mesh_el.findall(f'{prefix}triangles', ns) + mesh_el.findall(f'{prefix}polylist', ns)
        for prim in prims:
            inputs = prim.findall(f'{prefix}input', ns)
            stride = max(int(inp.attrib.get('offset', 0)) for inp in inputs) + 1
            v_off = next((int(inp.attrib.get('offset', 0)) for inp in inputs if inp.attrib.get('semantic') == 'VERTEX'), 0)
            p_el = prim.find(f'{prefix}p', ns)
            if p_el is not None and p_el.text:
                indices = np.fromstring(p_el.text, dtype=int, sep=' ')
                v_idx = indices[v_off::stride].reshape(-1, 3)
                sm_faces.append(np.hstack([np.full((len(v_idx), 1), 3), v_idx]))

        if sm_faces and v_count > 0:
            submeshes.append({
                'start': render_offset,
                'end': render_offset + v_count,
                'faces': np.vstack(sm_faces),
            })
        render_offset += v_count

    return submeshes

# ==============================================================================
# ==================== ЧАСТЬ 17: СОХРАНЕНИЕ DAE И СШИВКА ШВОВ ==================
# ==============================================================================
def save_modified_dae(base_filepath, output_path, new_all_vertices):
    """
    Replaces ONLY vertex POSITION coordinates in <library_geometries> mapped by exact POSITION source ID,
    preserving original LSTools metadata, ExportOrder, vertex colors, and Cloth Physics tables.
    """
    tree = ET.parse(base_filepath)
    root = tree.getroot()
    uri = root.tag.split('}')[0].strip('{') if '}' in root.tag else ''
    ns = {'c': uri} if uri else {}
    prefix = 'c:' if uri else ''

    source_slices = {}
    offset = 0
    for geom in root.findall(f'.//{prefix}geometry', ns):
        mesh_el = geom.find(f'{prefix}mesh', ns)
        if mesh_el is None:
            continue
        sources_len = {}
        for src in mesh_el.findall(f'{prefix}source', ns):
            fa = src.find(f'{prefix}float_array', ns)
            if fa is not None and fa.text:
                sources_len[src.attrib['id']] = len(fa.text.split()) // 3
        vertices_el = mesh_el.find(f'{prefix}vertices', ns)
        if vertices_el is None:
            continue
        pos_id = next(
            (inp.attrib['source'].lstrip('#') for inp in vertices_el.findall(f'{prefix}input', ns)
             if inp.attrib.get('semantic') == 'POSITION'), None
        )
        if not pos_id or pos_id not in sources_len:
            continue
        cnt = sources_len[pos_id]
        source_slices[pos_id] = (offset, offset + cnt)
        offset += cnt

    if not source_slices:
        raise ValueError("Failed to locate POSITION sources in <library_geometries>.")

    with open(base_filepath, 'r', encoding='utf-8') as f:
        raw_text = f.read()

    lib_match = re.search(r'(<library_geometries>)(.*?)(</library_geometries>)', raw_text, flags=re.DOTALL)
    if not lib_match:
        raise ValueError("Block <library_geometries> not found in the file.")

    lib_open, lib_body, lib_close = lib_match.group(1), lib_match.group(2), lib_match.group(3)
    updated_count = 0

    def replace_source_block(match):
        nonlocal updated_count
        source_block = match.group(0)
        src_id = match.group(1)
        if src_id not in source_slices:
            return source_block

        s_start, s_end = source_slices[src_id]
        chunk = new_all_vertices[s_start:s_end]

        def replace_float_array(fa_match):
            nonlocal updated_count
            open_tag, _, close_tag = fa_match.group(1), fa_match.group(2), fa_match.group(3)
            flat_strs = np.char.mod('%.6f', np.asarray(chunk, dtype=np.float64).ravel())
            new_nums = ' '.join(flat_strs.tolist())
            updated_count += len(chunk)
            return f"{open_tag}{new_nums}{close_tag}"

        return re.sub(
            r'(<float_array[^>]*>)(.*?)(</float_array>)',
            replace_float_array,
            source_block,
            count=1,
            flags=re.DOTALL
        )

    new_lib_body = re.sub(
        r'<source\b[^>]*\bid=["\']([^"\']+)["\'][^>]*>.*?</source>',
        replace_source_block,
        lib_body,
        flags=re.DOTALL
    )

    if updated_count == 0:
        raise ValueError("Failed to update vertices in <library_geometries>.")

    modified_text = raw_text[:lib_match.start()] + lib_open + new_lib_body + lib_close + raw_text[lib_match.end():]

    with open(output_path, 'w', encoding='utf-8', newline='') as f:
        f.write(modified_text)


def build_seam_groups(verts, tol=1e-6):
    """Precomputes duplicate vertex index groups once per mesh for fast O(1) seam stitching."""
    n = len(verts)
    if n == 0:
        return []
    tree = cKDTree(verts)
    pairs = tree.query_pairs(r=tol, output_type='ndarray')
    if len(pairs) == 0:
        return []

    parent = np.arange(n, dtype=np.int32)
    for a, b in pairs:
        ra, rb = int(a), int(b)
        while parent[ra] != ra:
            parent[ra] = parent[parent[ra]]
            ra = parent[ra]
        while parent[rb] != rb:
            parent[rb] = parent[parent[rb]]
            rb = parent[rb]
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        r = i
        while parent[r] != r:
            r = parent[r]
        parent[i] = r

    touched = np.unique(pairs)
    roots = parent[touched]
    order = np.argsort(roots)
    sorted_roots = roots[order]
    sorted_verts = touched[order]

    split_idx = np.flatnonzero(np.diff(sorted_roots)) + 1
    return [g for g in np.split(sorted_verts, split_idx) if len(g) > 1]


def stitch_duplicate_deltas(base_verts, deltas, tol=1e-6, seam_groups=None):
    """Ensures co-located vertices receive identical displacements using precomputed seam groups."""
    if deltas is None or len(base_verts) != len(deltas) or len(base_verts) == 0:
        return deltas
    groups = seam_groups if seam_groups is not None else build_seam_groups(base_verts, tol=tol)
    if not groups:
        return deltas
    stitched = deltas.copy()
    for grp in groups:
        stitched[grp] = np.mean(deltas[grp], axis=0)
    return stitched

# ==============================================================================
# ==================== ЧАСТЬ 18: ОСВЕЩЕНИЕ, НОРМАЛИ И ПОВЕРХНОСТНАЯ ПРИВЯЗКА ==
# ==============================================================================
def setup_camera_lighting(plotter):
    """Sets up studio three-point camera-attached lighting and SSAO shading."""
    plotter.remove_all_lights()
    key = pv.Light(light_type='camera light', position=(0.7, 0.8, 1.0), color='#fff8f0', intensity=0.95)
    fill = pv.Light(light_type='camera light', position=(-0.8, -0.3, 0.5), color='#dbe6ff', intensity=0.40)
    rim = pv.Light(light_type='camera light', position=(0.0, 1.0, -0.6), color='#ffffff', intensity=0.35)
    plotter.add_light(key)
    plotter.add_light(fill)
    plotter.add_light(rim)
    try:
        plotter.enable_ssao(radius=0.08, bias=0.005)
    except Exception:
        pass


def apply_smooth_normals(pv_mesh, seam_pairs=None):
    """Computes smooth normals and stitches them across UV seams without visible artifacts."""
    pv_mesh.compute_normals(
        cell_normals=False,
        point_normals=True,
        auto_orient_normals=False,
        consistent_normals=False,
        feature_angle=180.0,
        inplace=True
    )
    normals = pv_mesh.point_normals

    if seam_pairs is None:
        tree = cKDTree(pv_mesh.points)
        groups = tree.query_ball_tree(tree, r=1e-6)
        src_idx, dst_idx = [], []
        for i, idx_list in enumerate(groups):
            if len(idx_list) > 1:
                base_n = normals[i]
                for idx in idx_list:
                    if idx != i and np.dot(base_n, normals[idx]) > 0.3:
                        src_idx.append(i)
                        dst_idx.append(idx)
        seam_pairs = (np.array(src_idx, dtype=np.int32), np.array(dst_idx, dtype=np.int32))

    src_idx, dst_idx = seam_pairs
    if len(src_idx) > 0:
        smoothed = normals.copy()
        np.add.at(smoothed, src_idx, normals[dst_idx])
        norms = np.linalg.norm(smoothed, axis=1, keepdims=True)
        norms[norms < 1e-8] = 1.0
        pv_mesh.point_normals[:] = smoothed / norms

    return seam_pairs


def smooth_outfit_deltas(outfit_verts, deltas, k=12, radius=0.022):
    """Smooths displacement deltas across neighboring outfit vertices while preserving upper-body relief."""
    n = len(outfit_verts)
    if n <= 1 or deltas is None:
        return deltas
    k_eff = min(k, n)
    tree = cKDTree(outfit_verts)
    dists, idx = tree.query(outfit_verts, k=k_eff, distance_upper_bound=radius)
    if k_eff == 1:
        return deltas

    valid = np.isfinite(dists) & (idx < n)
    safe_idx = np.where(valid, idx, 0)
    w = np.where(valid, np.exp(-(dists / (radius * 0.5)) ** 2), 0.0)
    w_sum = np.sum(w, axis=1, keepdims=True)
    w_sum[w_sum < 1e-12] = 1.0
    w /= w_sum

    smoothed = np.einsum('ij,ijk->ik', w, deltas[safe_idx])
    return 0.45 * smoothed + 0.55 * deltas


def compute_surface_binding(source_verts, target_verts, k=8, max_cloth_dist=0.14):
    """
    Binds outfit/LOD vertices to the K nearest base body vertices.
    Preserves crisp morph transfer across chest, shoulders, jackets, sleeves, and robes,
    with gentle attenuation only on far-hanging cape/skirt tips while keeping at least 45% continuity.
    """
    k = min(k, len(source_verts))
    tree = cKDTree(source_verts)
    dists, indices = tree.query(target_verts, k=k)
    if k == 1:
        dists = dists[:, np.newaxis]
        indices = indices[:, np.newaxis]

    weights = 1.0 / (dists ** 2 + 1e-4)
    weights /= np.sum(weights, axis=1, keepdims=True)

    min_dist = dists[:, 0]
    falloff = np.ones(len(target_verts), dtype=np.float64)
    far_mask = min_dist > max_cloth_dist
    if np.any(far_mask):
        falloff[far_mask] = 0.45 + 0.55 * np.exp(-((min_dist[far_mask] - max_cloth_dist) / 0.12) ** 2)
    weights *= falloff[:, np.newaxis]

    return indices, weights

# ==============================================================================
# ==================== ЧАСТЬ 19: ОКНО ПРОГРЕССА ПАКЕТНОГО МОРФИНГА =============
# ==============================================================================
class BatchMorphProgressDialog(QDialog):
    """Modal progress window displaying batch outfit morphing status, cancel button, and failed items summary."""
    cancel_requested = pyqtSignal()

    def __init__(self, total_files, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Batch Outfit Morphing")
        self.resize(640, 460)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)

        self._failed_entries = []
        self._is_finished = False

        layout = QVBoxLayout(self)
        self.lbl_status = QLabel(f"Processing 0 / {total_files}...")
        self.lbl_status.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.lbl_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, max(1, total_files))
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setStyleSheet("font-family: Consolas, monospace; font-size: 11px;")
        layout.addWidget(self.log_box, stretch=1)

        btn_row = QHBoxLayout()
        self.btn_copy = QPushButton("Copy Log")
        self.btn_copy.setMinimumHeight(32)
        self.btn_copy.setVisible(False)
        self.btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.log_box.toPlainText()))

        self.btn_cancel = QPushButton("Cancel Batch")
        self.btn_cancel.setMinimumHeight(32)
        self.btn_cancel.setStyleSheet("font-weight: bold; background-color: #b03a2e; color: white;")
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)

        self.btn_ok = QPushButton("OK")
        self.btn_ok.setMinimumHeight(32)
        self.btn_ok.setStyleSheet("font-weight: bold; background-color: #3a7ebf; color: white;")
        self.btn_ok.setVisible(False)
        self.btn_ok.clicked.connect(self.accept)

        btn_row.addWidget(self.btn_copy)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_ok)
        layout.addLayout(btn_row)

    def _on_cancel_clicked(self):
        if self._is_finished:
            return
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setText("Cancelling...")
        self.lbl_status.setText("Cancelling after current file finishes...")
        self.cancel_requested.emit()

    def append_result(self, current_idx, total, status_code, message):
        self.progress_bar.setValue(current_idx)
        if self.btn_cancel.isEnabled():
            self.lbl_status.setText(f"Processing {current_idx} / {total}...")
        if status_code == "ok":
            self.log_box.append(f'<span style="color:#1e8449;"><b>[OK]</b> {message}</span>')
        elif status_code == "skip":
            self.log_box.append(f'<span style="color:#b7950b;"><b>[SKIPPED]</b> {message}</span>')
        else:
            self._failed_entries.append(message)
            self.log_box.append(f'<span style="color:#b03a2e;"><b>[ERROR]</b> {message}</span>')

    def finish(self, ok_count, skip_count, err_count, cancelled=False):
        self._is_finished = True
        self.setWindowFlag(Qt.WindowCloseButtonHint, True)
        self.btn_cancel.setVisible(False)

        if cancelled:
            self.lbl_status.setText(f"Cancelled! Morphed: {ok_count}, Skipped: {skip_count}, Failed: {err_count}")
            self.log_box.append('<br><span style="color:#d68910;"><b>[CANCELLED] Batch export stopped by user.</b></span>')
        else:
            self.lbl_status.setText(f"Completed! Morphed: {ok_count}, Skipped (no mesh): {skip_count}, Failed: {err_count}")

        if self._failed_entries:
            self.log_box.append("<br><hr>")
            self.log_box.append(
                f'<span style="color:#b03a2e; font-size:12px;">'
                f'<b>=== FAILED IMPORTS / EXPORTS ({len(self._failed_entries)}) ===</b></span>'
            )
            for idx, err_msg in enumerate(self._failed_entries, start=1):
                safe_msg = err_msg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                self.log_box.append(f'<span style="color:#b03a2e;"><b>{idx}.</b> {safe_msg}</span>')

        self.btn_copy.setVisible(True)
        self.btn_ok.setVisible(True)
        self.show()

# ==============================================================================
# ==================== ЧАСТЬ 20: ГЛАВНОЕ ОКНО — ИНИЦИАЛИЗАЦИЯ И LSLIB ===========
# ==============================================================================
class MorphEditorWindow(QMainWindow):
    """Main application window for morphing bodies and outfits with LOD support."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"BG3 Body & Outfit Morpher {program_version}")
        self.resize(1520, 800)

        self.base_file = ""
        self.base_vertices = None
        self.all_base_vertices = None
        self.geom_vert_ranges = []
        self.faces = None
        self.seam_groups = None

        self.ref_body_file = ""
        self.ref_body_verts = None
        self.ref_body_all_verts = None
        self.ref_body_faces = None
        self.ref_body_seam_groups = None
        self.bind_indices = None
        self.bind_weights = None

        self.orig_body_file = ""
        self.orig_body_verts = None
        self.orig_body_all_verts = None
        self.preset_body_delta = None
        self.preset_body_all_delta = None
        self.preset_outfit_delta = None

        self.base_pv_mesh = None
        self.morphed_pv_mesh = None
        self.ref_body_pv_mesh = None
        self.base_actor = None
        self.morphed_actor = None
        self.ref_body_actor = None
        self.morphs = []
        self._saved_morph_snapshot = {}

        self.active_mesh_color = "#d6b2a1"
        self._hovered_morph = None
        self._hovered_axis_info = None
        self._hover_guide_actor = None
        self._gizmo_visible = True

        if _SPLASH is not None:
            _SPLASH.set_progress(70, "Building user interface & 3D viewports...")
        self._init_ui()
        self._update_lslib_ui_state()

        if _SPLASH is not None:
            _SPLASH.set_progress(85, "Scanning Base_Bodies & loading default body...")
        self._populate_body_types()

        if _SPLASH is not None:
            _SPLASH.set_progress(100, "Ready!")
        QTimer.singleShot(150, self._check_lslib_on_startup)

    def _update_lslib_ui_state(self):
        """Updates LSLib status button based on Divine.exe availability."""
        btn = getattr(self, "btn_lslib_status", None)
        if btn is None:
            return
        try:
            has_divine = bool(find_divine_exe())
            if has_divine:
                btn.setText("LSLib: Ready ✓")
                btn.setStyleSheet("font-size: 10px; color: #1e8449; font-weight: bold; padding: 2px 6px;")
            else:
                btn.setText("Install LSLib (.gr2)")
                btn.setStyleSheet("font-size: 10px; color: #b03a2e; font-weight: bold; padding: 2px 6px;")
        except RuntimeError:
            pass

    def _check_lslib_on_startup(self):
        """Prompts to download LSLib if missing, or pre-builds Gr2Patcher.dll in background."""
        if find_divine_exe():
            try:
                ensure_gr2_patcher_built()
            except Exception:
                pass
            return
        reply = QMessageBox.question(
            self,
            "LSLib Not Found",
            "LSLib (Divine.exe) is required to import and export Baldur's Gate 3 .gr2 files directly.\n\n"
            "Would you like to download and install the latest LSLib release automatically into Tools/LSLib?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes
        )
        if reply == QMessageBox.Yes:
            self.install_or_update_lslib()

    def install_or_update_lslib(self):
        """Opens the download dialog to install or update LSLib from GitHub, with local .zip fallback."""
        dlg = LSLibSetupDialog(self)
        if dlg.exec_() == QDialog.Accepted:
            self._update_lslib_ui_state()
            self._populate_body_types(preserve_selection=True)
            QMessageBox.information(self, "LSLib Installed", f"Divine.exe is ready:\n{dlg.divine_path}")
        elif dlg.error_msg:
            reply = QMessageBox.question(
                self,
                "LSLib Download Failed",
                f"Could not download LSLib automatically:\n{dlg.error_msg}\n\n"
                "Would you like to select a downloaded ExportTool-*.zip archive from your computer instead?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes
            )
            if reply == QMessageBox.Yes:
                zip_path, _ = QFileDialog.getOpenFileName(
                    self, "Select LSLib Archive", get_app_dir(), "ZIP Archives (*.zip)"
                )
                if zip_path:
                    try:
                        divine = extract_lslib_zip(zip_path)
                        self._update_lslib_ui_state()
                        self._populate_body_types(preserve_selection=True)
                        QMessageBox.information(self, "LSLib Installed", f"Divine.exe is ready:\n{divine}")
                    except Exception as ex:
                        show_copyable_error(self, "Extract Error", ex)

    def _toggle_base_viewport(self, collapsed):
        """Collapses or expands the left base model viewport, shifting the control panel left."""
        self.left_panel.setVisible(not collapsed)
        if collapsed:
            self.btn_toggle_base_view.setText("▶ Show Base View")
        else:
            self.btn_toggle_base_view.setText("◀ Hide Base View")
            if self.base_actor is not None:
                self.base_actor.GetProperty().SetEdgeVisibility(self.chk_edges.isChecked())
            self.plotter_base.render()
        self.plotter_morphed.render()

    def _toggle_gizmo_visibility(self, hidden):
        """Shows or hides the 3D axis gizmo in the bottom-right corner of the morphed viewport."""
        self._gizmo_visible = not hidden
        self.btn_toggle_gizmo.setText("Show Gizmo" if hidden else "Hide Gizmo")
        gizmo_ren = getattr(self, "_gizmo_renderer", None)
        if gizmo_ren is not None:
            for p in gizmo_ren.GetViewProps():
                p.SetVisibility(1 if self._gizmo_visible else 0)
            self._gizmo_drag_arc = None
            self._reset_gizmo_colors()
            self.plotter_morphed.render()

    def show_info_dialog(self):
        """Opens the built-in English documentation and user guide dialog."""
        dlg = InfoDialog(self)
        dlg.exec_()

# ==============================================================================
# ==================== ЧАСТЬ 21: ПОСТРОЕНИЕ 3D-ГИЗМО ОСЕЙ ======================
# ==============================================================================
    def _add_morphed_axes(self):
        """Adds an interactive X, Y, Z axis gizmo (30% smaller, shifted closer to the model)."""
        ren_win = self.plotter_morphed.ren_win
        if getattr(self, "_gizmo_renderer", None) is not None:
            try:
                ren_win.RemoveRenderer(self._gizmo_renderer)
            except Exception:
                pass

        gizmo_ren = vtk.vtkRenderer()
        gizmo_ren.SetViewport(0.54, 0.02, 0.99, 0.36)
        gizmo_ren.SetLayer(1)
        gizmo_ren.InteractiveOff()
        ren_win.SetNumberOfLayers(2)
        ren_win.AddRenderer(gizmo_ren)
        self._gizmo_renderer = gizmo_ren
        self._gizmo_actors = {}
        self._gizmo_base_colors = {}
        self._gizmo_last_axis_sign = {0: 1.0, 1: 1.0, 2: 1.0}
        self._gizmo_drag_arc = None
        self._gizmo_last_mouse_pos = None

        axis_defs = [
            (0, (1.0, 0.0, 0.0), (0.95, 0.25, 0.25), "X"),
            (1, (0.0, 1.0, 0.0), (0.25, 0.90, 0.35), "Y"),
            (2, (0.0, 0.0, 1.0), (0.30, 0.55, 1.00), "Z"),
        ]
        for ax_idx, direction, rgb, label_txt in axis_defs:
            arrow_mesh = pv.Arrow(
                start=(0.0, 0.0, 0.0),
                direction=direction,
                tip_length=0.28,
                tip_radius=0.085,
                shaft_radius=0.028,
                scale=1.0
            )
            mapper = vtk.vtkPolyDataMapper()
            mapper.SetInputData(arrow_mesh)
            actor = vtk.vtkActor()
            actor.SetMapper(mapper)
            actor.GetProperty().SetColor(*rgb)
            actor.GetProperty().SetAmbient(0.45)
            actor.GetProperty().SetDiffuse(0.75)
            gizmo_ren.AddActor(actor)

            key = ("axis", ax_idx)
            self._gizmo_actors[key] = actor
            self._gizmo_base_colors[key] = rgb

            txt_src = vtk.vtkVectorText()
            txt_src.SetText(label_txt)
            txt_mapper = vtk.vtkPolyDataMapper()
            txt_mapper.SetInputConnection(txt_src.GetOutputPort())
            follower = vtk.vtkFollower()
            follower.SetMapper(txt_mapper)
            follower.SetScale(0.18, 0.18, 0.18)
            follower.SetPosition(*(np.array(direction) * 1.12))
            follower.GetProperty().SetColor(1.0, 1.0, 1.0)
            follower.SetCamera(gizmo_ren.GetActiveCamera())
            gizmo_ren.AddActor(follower)

        arc_defs = [
            (2, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.85, 0.20)),
            (0, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (0.20, 0.90, 0.95)),
            (1, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.95, 0.35, 0.90)),
        ]
        arc_r = 0.62
        angles = np.linspace(np.deg2rad(14), np.deg2rad(76), 24)
        for rot_ax, v1, v2, rgb in arc_defs:
            v1_arr = np.array(v1, dtype=np.float64)
            v2_arr = np.array(v2, dtype=np.float64)
            pts = np.array([arc_r * (np.cos(a) * v1_arr + np.sin(a) * v2_arr) for a in angles])
            arc_line = pv.lines_from_points(pts)
            arc_tube = arc_line.tube(radius=0.024)

            mapper = vtk.vtkPolyDataMapper()
            mapper.SetInputData(arc_tube)
            actor = vtk.vtkActor()
            actor.SetMapper(mapper)
            actor.GetProperty().SetColor(*rgb)
            actor.GetProperty().SetAmbient(0.55)
            actor.GetProperty().SetDiffuse(0.65)
            gizmo_ren.AddActor(actor)

            key = ("arc", rot_ax)
            self._gizmo_actors[key] = actor
            self._gizmo_base_colors[key] = rgb

        for p in gizmo_ren.GetViewProps():
            p.SetVisibility(1 if getattr(self, "_gizmo_visible", True) else 0)

        g_cam = gizmo_ren.GetActiveCamera()
        g_cam.SetFocalPoint(0.0, 0.0, 0.0)
        g_cam.SetPosition(0.0, 0.0, -5.6)
        g_cam.SetViewUp(0.0, 1.0, 0.0)
        gizmo_ren.ResetCameraClippingRange()
        self._sync_gizmo_camera()

        if not getattr(self, "_gizmo_events_bound", False):
            self._setup_axis_gizmo_events()
            self._gizmo_events_bound = True

# ==============================================================================
# ==================== ЧАСТЬ 22: СИНХРОНИЗАЦИЯ И ВЫБОР ЭЛЕМЕНТОВ ГИЗМО =========
# ==============================================================================
    def _sync_gizmo_camera(self):
        """Matches the orientation of the corner axis gizmo camera with the main viewport camera."""
        gizmo_ren = getattr(self, "_gizmo_renderer", None)
        if gizmo_ren is None:
            return
        main_cam = self.plotter_morphed.camera
        g_cam = gizmo_ren.GetActiveCamera()
        pos = np.array(main_cam.position, dtype=np.float64)
        foc = np.array(main_cam.focal_point, dtype=np.float64)
        direction = pos - foc
        norm = np.linalg.norm(direction)
        if norm > 1e-8:
            direction /= norm
            g_cam.SetFocalPoint(0.0, 0.0, 0.0)
            g_cam.SetPosition(*(direction * 4.85))
            g_cam.SetViewUp(*main_cam.up)
            gizmo_ren.ResetCameraClippingRange()

    def _reset_gizmo_colors(self):
        """Restores default RGB colors for all gizmo arrows and rotation arcs."""
        for key, actor in getattr(self, "_gizmo_actors", {}).items():
            actor.GetProperty().SetColor(*self._gizmo_base_colors[key])

    def _pick_gizmo_element(self, x, y):
        """Picks a gizmo arrow or rotation arc under screen coordinates (x, y) when visible."""
        if not getattr(self, "_gizmo_visible", True):
            return None
        gizmo_ren = getattr(self, "_gizmo_renderer", None)
        if gizmo_ren is None:
            return None
        picker = vtk.vtkPropPicker()
        if picker.Pick(x, y, 0.0, gizmo_ren):
            picked_actor = picker.GetActor()
            for key, actor in self._gizmo_actors.items():
                if actor == picked_actor:
                    return key
        return None

# ==============================================================================
# ==================== ЧАСТЬ 23: ВРАЩЕНИЕ КАМЕРЫ И СОБЫТИЯ ГИЗМО ОСЕЙ ==========
# ==============================================================================
    def _align_camera_to_axis(self, axis_idx):
        """Aligns both 3D viewports along the clicked axis (toggles + / - side on repeated click)."""
        if self.base_pv_mesh is None:
            return

        ref_pts = self.ref_body_verts if (self.ref_body_verts is not None and len(self.ref_body_verts) > 0) else self.base_pv_mesh.points
        p_min = np.percentile(ref_pts, 1, axis=0)
        p_max = np.percentile(ref_pts, 99, axis=0)
        extents = p_max - p_min
        center = 0.5 * (p_min + p_max)
        height_axis = 1 if extents[1] >= extents[2] else 2

        cur_pos = np.array(self.plotter_base.camera_position[0], dtype=np.float64)
        dist = float(np.linalg.norm(cur_pos - center))
        if dist < 1e-4 or np.isnan(dist):
            dist = float(np.max(extents)) * 3.6

        sign = self._gizmo_last_axis_sign.get(axis_idx, 1.0)
        self._gizmo_last_axis_sign[axis_idx] = -sign

        offset = np.zeros(3, dtype=np.float64)
        offset[axis_idx] = sign * dist

        if axis_idx == height_axis:
            up_vec = (0.0, 0.0, -1.0) if height_axis == 1 else (0.0, 1.0, 0.0)
        else:
            up_vec = (0.0, 1.0, 0.0) if height_axis == 1 else (0.0, 0.0, 1.0)

        cam_pos_tuple = tuple(float(x) for x in (center + offset))
        center_tuple = tuple(float(x) for x in center)

        for plotter in (self.plotter_base, self.plotter_morphed):
            cam = plotter.camera
            cam.SetFocalPoint(*center_tuple)
            cam.SetPosition(*cam_pos_tuple)
            cam.SetViewUp(*up_vec)
            plotter.reset_camera_clipping_range()

        self._sync_gizmo_camera()
        self.plotter_base.render()
        self.plotter_morphed.render()

    def _rotate_camera_around_axis(self, rot_axis, angle_deg):
        """Rotates the camera around a world axis (0: X, 1: Y, 2: Z) by angle_deg."""
        if self.base_pv_mesh is None:
            return

        cam_pos, foc_pt, view_up = self.plotter_base.camera_position
        pos = np.array(cam_pos, dtype=np.float64)
        foc = np.array(foc_pt, dtype=np.float64)
        up = np.array(view_up, dtype=np.float64)

        k = np.zeros(3, dtype=np.float64)
        k[rot_axis] = 1.0
        theta = np.deg2rad(angle_deg)
        cos_t = np.cos(theta)
        sin_t = np.sin(theta)

        def rodrigues(v):
            return v * cos_t + np.cross(k, v) * sin_t + k * np.dot(k, v) * (1.0 - cos_t)

        new_pos = foc + rodrigues(pos - foc)
        new_up = rodrigues(up)

        for plotter in (self.plotter_base, self.plotter_morphed):
            cam = plotter.camera
            cam.SetFocalPoint(*[float(x) for x in foc])
            cam.SetPosition(*[float(x) for x in new_pos])
            cam.SetViewUp(*[float(x) for x in new_up])
            plotter.reset_camera_clipping_range()

        self._sync_gizmo_camera()
        self.plotter_base.render()
        self.plotter_morphed.render()

    def _setup_axis_gizmo_events(self):
        """Binds VTK interactor observers for axis alignment clicks, arc drag rotation, and camera sync."""
        iren = self.plotter_morphed.iren.interactor
        base_iren = self.plotter_base.iren.interactor
        obs_ids = {}

        def abort_event(key):
            cid = obs_ids.get(key)
            if cid is not None:
                cmd = iren.GetCommand(cid)
                if cmd is not None:
                    cmd.AbortFlagOn()

        def on_left_press(obj, event):
            x, y = iren.GetEventPosition()
            hit = self._pick_gizmo_element(x, y)
            if hit is not None:
                self._reset_gizmo_colors()
                self._gizmo_actors[hit].GetProperty().SetColor(1.0, 0.95, 0.35)
                kind, idx = hit
                if kind == "axis":
                    self._align_camera_to_axis(idx)
                elif kind == "arc":
                    self._gizmo_drag_arc = idx
                    self._gizmo_last_mouse_pos = (x, y)
                self.plotter_morphed.render()
                abort_event("press")

        def on_mouse_move(obj, event):
            if self._gizmo_drag_arc is not None and self._gizmo_last_mouse_pos is not None:
                x, y = iren.GetEventPosition()
                lx, ly = self._gizmo_last_mouse_pos
                dx = x - lx
                dy = y - ly
                self._gizmo_last_mouse_pos = (x, y)
                angle_deg = (dx - dy) * 0.65
                self._rotate_camera_around_axis(self._gizmo_drag_arc, angle_deg)
                abort_event("move")
            else:
                self._sync_gizmo_camera()

        def on_left_release(obj, event):
            if self._gizmo_drag_arc is not None:
                self._gizmo_drag_arc = None
                self._gizmo_last_mouse_pos = None
                self._reset_gizmo_colors()
                self.plotter_morphed.render()
                abort_event("release")
            else:
                self._reset_gizmo_colors()
                self._sync_gizmo_camera()

        def on_any_camera_move(obj, event):
            self._sync_gizmo_camera()

        obs_ids["press"] = iren.AddObserver("LeftButtonPressEvent", on_left_press, 10.0)
        obs_ids["move"] = iren.AddObserver("MouseMoveEvent", on_mouse_move, 10.0)
        obs_ids["release"] = iren.AddObserver("LeftButtonReleaseEvent", on_left_release, 10.0)
        iren.AddObserver("RenderEvent", on_any_camera_move)
        base_iren.AddObserver("RenderEvent", on_any_camera_move)

# ==============================================================================
# ==================== ЧАСТЬ 24: ИНТЕРФЕЙС — ЛЕВАЯ И ВЕРХНЯЯ ПАНЕЛИ ============
# ==============================================================================
    def _init_ui(self):
        """Builds the menu bar, two 3D viewports with X/Y/Z axes, and the central control panel."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(10)

        self.left_panel = QWidget()
        left_layout = QVBoxLayout(self.left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        lbl_left = QLabel("Original Model (Base)")
        lbl_left.setAlignment(Qt.AlignCenter)
        lbl_left.setStyleSheet("font-weight: bold; padding: 4px;")
        self.plotter_base = QtInteractor(self)
        self.plotter_base.set_background("#232528")
        left_layout.addWidget(lbl_left)
        left_layout.addWidget(self.plotter_base.interactor, stretch=1)
        main_layout.addWidget(self.left_panel, stretch=3)

        center_panel = QWidget()
        center_panel.setMinimumWidth(410)
        center_panel.setMaximumWidth(450)
        center_layout = QVBoxLayout(center_panel)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(8)

        top_bar_row = QHBoxLayout()
        top_bar_row.setSpacing(6)
        self.btn_toggle_base_view = QPushButton("◀ Hide Base View")
        self.btn_toggle_base_view.setCheckable(True)
        self.btn_toggle_base_view.setChecked(False)
        self.btn_toggle_base_view.setFixedHeight(24)
        self.btn_toggle_base_view.setToolTip("Collapse or expand the left Original Model viewport")
        self.btn_toggle_base_view.setStyleSheet("font-size: 11px; font-weight: bold; text-align: left; padding: 2px 8px;")
        self.btn_toggle_base_view.toggled.connect(self._toggle_base_viewport)

        btn_info = QPushButton("Info")
        btn_info.setFixedHeight(24)
        btn_info.setToolTip("Open user guide and documentation")
        btn_info.setStyleSheet("font-size: 11px; font-weight: bold; color: #1b5e91; padding: 2px 10px;")
        btn_info.clicked.connect(self.show_info_dialog)

        self.btn_lslib_status = QPushButton("Install LSLib (.gr2)")
        self.btn_lslib_status.setFixedHeight(24)
        self.btn_lslib_status.setToolTip("Download or update LSLib (Divine.exe) from GitHub")
        self.btn_lslib_status.clicked.connect(self.install_or_update_lslib)

        top_bar_row.addWidget(self.btn_toggle_base_view, stretch=1)
        top_bar_row.addWidget(btn_info)
        top_bar_row.addWidget(self.btn_lslib_status)
        center_layout.addLayout(top_bar_row)

        file_bar = QFrame()
        file_bar.setFrameShape(QFrame.StyledPanel)
        file_bar_layout = QVBoxLayout(file_bar)
        file_bar_layout.setSpacing(6)

        row_select = QGridLayout()
        row_select.setHorizontalSpacing(6)
        row_select.setVerticalSpacing(2)
        row_select.setColumnStretch(0, 1)
        row_select.setColumnStretch(1, 1)

        lbl_cmb_body = QLabel("Reference Body:")
        lbl_cmb_body.setStyleSheet("font-size: 10px; font-weight: bold; color: #555555;")

        lbl_cmb_outfit = QLabel("Outfit:")
        lbl_cmb_outfit.setStyleSheet("font-size: 10px; font-weight: bold; color: #555555;")

        lbl_cmb_preset = QLabel("Body Preset:")
        lbl_cmb_preset.setStyleSheet("font-size: 10px; font-weight: bold; color: #555555;")

        self.cmb_body_type = QComboBox()
        self.cmb_body_type.setToolTip("Select reference base body from Base_Bodies")
        self.cmb_body_type.setMinimumWidth(0)
        self.cmb_body_type.currentIndexChanged.connect(self._on_body_type_changed)

        self.cmb_outfit = QComboBox()
        self.cmb_outfit.setToolTip("Select matching outfit from Base_Outfit")
        self.cmb_outfit.setMinimumWidth(0)
        self.cmb_outfit.currentIndexChanged.connect(self._on_outfit_changed)

        self.cmb_preset = QComboBox()
        self.cmb_preset.setToolTip("Select body preset from Morph_Presets")
        self.cmb_preset.setMinimumWidth(0)
        self.cmb_preset.currentIndexChanged.connect(self._on_preset_changed)

        row_select.addWidget(lbl_cmb_body, 0, 0)
        row_select.addWidget(lbl_cmb_outfit, 0, 1)
        row_select.addWidget(self.cmb_body_type, 1, 0)
        row_select.addWidget(self.cmb_outfit, 1, 1)
        row_select.addWidget(lbl_cmb_preset, 2, 0)
        row_select.addWidget(self.cmb_preset, 3, 0)
        file_bar_layout.addLayout(row_select)

# ==============================================================================
# ==================== ЧАСТЬ 25: ИНТЕРФЕЙС — КНОПКИ ЭКСПОРТА ===================
# ==============================================================================
        row_actions = QHBoxLayout()
        row_actions.setSpacing(6)
        btn_save_preset = QPushButton("Save Preset")
        btn_save_preset.clicked.connect(self.save_preset)
        btn_reset = QPushButton("Reset All to 0")
        btn_reset.clicked.connect(self.reset_sliders)
        row_actions.addWidget(btn_save_preset)
        row_actions.addWidget(btn_reset)
        file_bar_layout.addLayout(row_actions)

        row_checks = QHBoxLayout()
        row_checks.setSpacing(6)
        self.chk_edges = QCheckBox("Show Wireframe")
        self.chk_edges.setChecked(False)
        self.chk_edges.stateChanged.connect(self.toggle_edges)

        self.chk_show_body = QCheckBox("Show Body Under Outfit")
        self.chk_show_body.setChecked(True)
        self.chk_show_body.stateChanged.connect(self.toggle_ref_body_visibility)
        self.chk_show_body.setEnabled(False)

        row_checks.addWidget(self.chk_edges, alignment=Qt.AlignCenter)
        row_checks.addWidget(self.chk_show_body, alignment=Qt.AlignCenter)
        file_bar_layout.addLayout(row_checks)

        center_layout.addWidget(file_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.sliders_container = QWidget()
        self.sliders_layout = QVBoxLayout(self.sliders_container)
        self.sliders_layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(self.sliders_container)
        center_layout.addWidget(scroll, stretch=1)

        save_grid = QGridLayout()
        save_grid.setHorizontalSpacing(6)
        save_grid.setVerticalSpacing(5)
        save_grid.setColumnStretch(0, 2)
        save_grid.setColumnStretch(1, 1)

        btn_save_game = QPushButton("Save this outfit to the game folders")
        btn_save_game.setMinimumHeight(34)
        btn_save_game.setMinimumWidth(0)
        btn_save_game.setStyleSheet("font-weight: bold; font-size: 11px; background-color: #4caf50; color: white;")
        btn_save_game.setToolTip("Export this outfit directly into the game's Data folder preserving subfolders")
        btn_save_game.clicked.connect(self.save_result_to_game)

        btn_save = QPushButton("Save to Morphed_Outfit")
        btn_save.setMinimumHeight(34)
        btn_save.setMinimumWidth(0)
        btn_save.setStyleSheet("font-weight: bold; font-size: 11px; background-color: #3a7ebf; color: white;")
        btn_save.setToolTip("Save this morphed outfit into the local Morphed_Outfit folder")
        btn_save.clicked.connect(self.save_result)

        btn_save_all_game = QPushButton("Save all for this body to game")
        btn_save_all_game.setMinimumHeight(34)
        btn_save_all_game.setMinimumWidth(0)
        btn_save_all_game.setStyleSheet("font-weight: bold; font-size: 11px; background-color: #43a047; color: white;")
        btn_save_all_game.setToolTip("Batch-export all matching outfits for the active body into the game's Data folder")
        btn_save_all_game.clicked.connect(self.save_all_available_outfits_to_game)

        btn_save_all = QPushButton("Save all to Morphed_Outfit")
        btn_save_all.setMinimumHeight(34)
        btn_save_all.setMinimumWidth(0)
        btn_save_all.setStyleSheet("font-weight: bold; font-size: 11px; background-color: #2e6da4; color: white;")
        btn_save_all.setToolTip("Batch-save all matching outfits for the active body into the local Morphed_Outfit folder")
        btn_save_all.clicked.connect(self.save_all_available_outfits)

        btn_save_all_bodies_game = QPushButton("Save all for all bodies to game")
        btn_save_all_bodies_game.setMinimumHeight(34)
        btn_save_all_bodies_game.setMinimumWidth(0)
        btn_save_all_bodies_game.setStyleSheet("font-weight: bold; font-size: 11px; background-color: #1e5631; color: white;")
        btn_save_all_bodies_game.setToolTip("Choose presets per body type and batch-export all matching outfits to the game folders")
        btn_save_all_bodies_game.clicked.connect(self.save_all_body_types_outfits_to_game)

        btn_clean_game = QPushButton("Clean game folders")
        btn_clean_game.setMinimumHeight(34)
        btn_clean_game.setMinimumWidth(0)
        btn_clean_game.setStyleSheet("font-weight: bold; font-size: 11px; background-color: #b03a2e; color: white;")
        btn_clean_game.setToolTip("Remove morphed outfit files from game Data folders so the game uses native models again")
        btn_clean_game.clicked.connect(self.clean_game_folders)

        save_grid.addWidget(btn_save_game, 0, 0)
        save_grid.addWidget(btn_save, 0, 1)
        save_grid.addWidget(btn_save_all_game, 1, 0)
        save_grid.addWidget(btn_save_all, 1, 1)
        save_grid.addWidget(btn_save_all_bodies_game, 2, 0)
        save_grid.addWidget(btn_clean_game, 2, 1)
        center_layout.addLayout(save_grid)

        main_layout.addWidget(center_panel, stretch=3)

# ==============================================================================
# ==================== ЧАСТЬ 26: ИНТЕРФЕЙС — ПРАВЫЙ 3D-ВЬЮПОРТ =================
# ==============================================================================
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        lbl_right = QLabel("Morphed Model (Result)")
        lbl_right.setAlignment(Qt.AlignCenter)
        lbl_right.setStyleSheet("font-weight: bold; padding: 4px;")
        right_layout.addWidget(lbl_right)

        self.plotter_morphed = QtInteractor(self)
        self.plotter_morphed.set_background("#282a2e")
        self._add_morphed_axes()
        right_layout.addWidget(self.plotter_morphed.interactor, stretch=1)

        right_footer = QHBoxLayout()
        right_footer.setContentsMargins(2, 0, 2, 0)
        right_footer.setSpacing(8)

        self.btn_toggle_gizmo = QPushButton("Hide Gizmo")
        self.btn_toggle_gizmo.setCheckable(True)
        self.btn_toggle_gizmo.setChecked(False)
        self.btn_toggle_gizmo.setFixedHeight(24)
        self.btn_toggle_gizmo.setToolTip("Show or hide the 3D axis gizmo")
        self.btn_toggle_gizmo.setStyleSheet("font-size: 11px; font-weight: bold; padding: 2px 10px;")
        self.btn_toggle_gizmo.toggled.connect(self._toggle_gizmo_visibility)

        btn_reset_cam = QPushButton("Reset Camera")
        btn_reset_cam.setFixedHeight(24)
        btn_reset_cam.setToolTip("Return camera to the default front T-pose view")
        btn_reset_cam.setStyleSheet("font-size: 11px; font-weight: bold; padding: 2px 10px;")
        btn_reset_cam.clicked.connect(self.reset_camera_view)

        right_footer.addWidget(self.btn_toggle_gizmo)
        right_footer.addStretch(1)
        right_footer.addWidget(btn_reset_cam)
        right_layout.addLayout(right_footer)

        main_layout.addWidget(right_panel, stretch=3)

# ==============================================================================
# ==================== ЧАСТЬ 27: СПИСКИ ТЕЛА, ПРЕСЕТОВ И ОДЕЖДЫ ================
# ==============================================================================
    def _populate_body_types(self, preserve_selection=False):
        """Populates the reference body dropdown strictly from Base_Bodies (.dae / .gr2 containing 'NKD_Body')."""
        prev_base = os.path.abspath(self.orig_body_file) if (preserve_selection and self.orig_body_file) else ""

        self.cmb_body_type.blockSignals(True)
        self.cmb_body_type.clear()

        base_bodies_dir = os.path.join(get_app_dir(), "Base_Bodies")
        entries = []
        if os.path.isdir(base_bodies_dir):
            for fname in sorted(os.listdir(base_bodies_dir)):
                if fname.lower().endswith((".dae", ".gr2")) and "NKD_BODY" in fname.upper():
                    entries.append((os.path.splitext(fname)[0], os.path.join(base_bodies_dir, fname), fname))

        if not entries:
            self.cmb_body_type.addItem("No NKD_Body files in Base_Bodies", "")
            self.cmb_body_type.blockSignals(False)
            self._populate_presets("")
            return

        target_idx = 0
        for idx, (display_name, full_path, raw_fname) in enumerate(entries):
            self.cmb_body_type.addItem(display_name, full_path)

            if prev_base and os.path.abspath(full_path) == prev_base:
                target_idx = idx
            elif not prev_base and raw_fname.upper().startswith(("LARGE_F_NKD_BODY", "HUM_FS_NKD_BODY")):
                target_idx = idx

        self.cmb_body_type.setCurrentIndex(target_idx)
        self.cmb_body_type.blockSignals(False)

        selected_path = self.cmb_body_type.currentData()
        base_stem = os.path.splitext(os.path.basename(selected_path))[0] if selected_path else ""
        self._populate_presets(base_stem, preserve_selection=preserve_selection)

        if not preserve_selection and selected_path and os.path.exists(selected_path):
            self.load_body_type_file(selected_path)

    def _populate_presets(self, base_body_stem, preserve_selection=False):
        """Populates the body preset dropdown strictly from Morph_Presets matching the selected reference body."""
        prev_preset = os.path.abspath(self.ref_body_file) if (preserve_selection and self.ref_body_file) else ""

        self.cmb_preset.blockSignals(True)
        self.cmb_preset.clear()
        self.cmb_preset.addItem("None (Base body)", "")

        presets_dir = os.path.join(get_app_dir(), "Morph_Presets")
        if not base_body_stem or not os.path.isdir(presets_dir):
            self.cmb_preset.blockSignals(False)
            return

        expected_prefix = f"{base_body_stem}_PRESET_".upper()
        entries = []
        for fname in sorted(os.listdir(presets_dir)):
            if not fname.lower().endswith((".dae", ".gr2")):
                continue
            stem = os.path.splitext(fname)[0]
            if stem.upper().startswith(expected_prefix):
                short_name = stem[len(expected_prefix):] or stem
                entries.append((short_name, os.path.join(presets_dir, fname)))

        target_idx = 0
        for idx, (display_name, full_path) in enumerate(entries, start=1):
            self.cmb_preset.addItem(display_name, full_path)
            if prev_preset and os.path.abspath(full_path) == prev_preset:
                target_idx = idx

        self.cmb_preset.setCurrentIndex(target_idx)
        self.cmb_preset.blockSignals(False)

    def _populate_outfits(self, prefix_name):
        """Recursively populates the outfit dropdown from Base_Outfit matching the body or its master-body group."""
        self.cmb_outfit.blockSignals(True)
        self.cmb_outfit.clear()
        self.cmb_outfit.addItem("None (Body only)", "")

        outfits_dir = os.path.join(get_app_dir(), "Base_Outfit")
        if not os.path.isdir(outfits_dir):
            self.cmb_outfit.blockSignals(False)
            return

        prefixes = _get_outfit_prefixes_for_body(prefix_name)
        found_items = []
        for root, _, files in os.walk(outfits_dir):
            for fname in files:
                if fname.lower().endswith((".dae", ".gr2")) and fname.upper().startswith(prefixes):
                    full_path = os.path.join(root, fname)
                    rel_path = os.path.relpath(full_path, outfits_dir)
                    stem = os.path.splitext(fname)[0]
                    found_items.append((stem.lower(), stem, full_path, rel_path))

        found_items.sort(key=lambda x: x[0])
        for _, display_name, full_path, rel_path in found_items:
            idx = self.cmb_outfit.count()
            self.cmb_outfit.addItem(display_name, full_path)
            self.cmb_outfit.setItemData(idx, rel_path, Qt.ToolTipRole)

        self.cmb_outfit.setCurrentIndex(0)
        self.cmb_outfit.blockSignals(False)

    def _on_body_type_changed(self, index):
        """Loads the selected base body and refreshes the matching presets list."""
        path = self.cmb_body_type.itemData(index)
        if path and os.path.exists(path):
            base_stem = os.path.splitext(os.path.basename(path))[0]
            self._populate_presets(base_stem, preserve_selection=False)
            self.load_body_type_file(path)

    def _on_preset_changed(self, index):
        """Loads the selected preset (or reverts to the base body), preserving active outfit and camera."""
        preset_path = self.cmb_preset.itemData(index)
        target_body = preset_path if (preset_path and os.path.exists(preset_path)) else self.cmb_body_type.currentData()
        if not target_body or not os.path.exists(target_body):
            return

        active_outfit = self.cmb_outfit.currentData()
        has_outfit = bool(active_outfit and os.path.exists(active_outfit))

        self.load_body_type_file(
            target_body,
            refresh_outfits=False,
            preserve_camera=True
        )
        if has_outfit:
            self.load_outfit_file(active_outfit)

    def _on_outfit_changed(self, index):
        """Loads the selected outfit or reverts back to the active body/preset while preserving sliders and camera."""
        path = self.cmb_outfit.itemData(index)
        if not path:
            if self.ref_body_file and os.path.exists(self.ref_body_file):
                saved_state = self._capture_current_morph_state()
                self.load_body_type_file(
                    self.ref_body_file,
                    refresh_outfits=False,
                    preserved_state=saved_state,
                    preserve_camera=True
                )
            return

        if os.path.exists(path):
            self.load_outfit_file(path)


# ==============================================================================
# ==================== ЧАСТЬ 28: ПРИВЯЗКА ОДЕЖДЫ И УПРАВЛЕНИЕ КАМЕРОЙ ==========
# ==============================================================================
    def toggle_ref_body_visibility(self):
        """Toggles visibility of the reference body underneath the outfit in the right viewport."""
        if self.ref_body_actor is not None:
            self.ref_body_actor.SetVisibility(self.chk_show_body.isChecked())
            self.plotter_morphed.render()

    def _build_masked_body_faces(self):
        """
        Builds faces for the reference body under outfit, automatically hiding body submeshes
        (feet, calves, thighs, etc.) that are enclosed inside the loaded outfit mesh.
        """
        if not self.ref_body_file or self.base_vertices is None or self.faces is None:
            return self.ref_body_faces

        try:
            body_dae = resolve_to_dae_path(self.ref_body_file)
            submeshes = parse_dae_primary_submeshes(body_dae)
            if len(submeshes) <= 1:
                return self.ref_body_faces

            outfit_surf = pv.PolyData(self.base_vertices, self.faces)
            outfit_tree = cKDTree(self.base_vertices)
            body_verts = self.ref_body_verts

            visible_faces = []
            for sm in submeshes:
                s, e = sm['start'], sm['end']
                sm_pts = body_verts[s:e]
                if len(sm_pts) == 0:
                    continue

                dists, _ = outfit_tree.query(sm_pts, k=1)
                near_ratio = np.mean(dists < 0.025)
                if near_ratio > 0.65:
                    try:
                        sel = pv.PolyData(sm_pts).select_enclosed_points(outfit_surf, tolerance=0.005, check_surface=False)
                        inside_mask = np.asarray(sel['SelectedPoints'], dtype=bool)
                        if np.mean(inside_mask) > 0.55:
                            continue
                    except Exception:
                        if near_ratio > 0.80:
                            continue

                shifted_faces = sm['faces'].copy()
                shifted_faces[:, 1:] += s
                visible_faces.append(shifted_faces)

            if visible_faces:
                return np.vstack(visible_faces)
            return np.empty((0, 4), dtype=int)
        except Exception:
            return self.ref_body_faces

    def _bind_outfit_to_ref_body(self):
        """Binds active outfit vertices to the un-morphed base body and transfers any preset body delta."""
        if self.ref_body_verts is None or self.all_base_vertices is None:
            return

        bind_source_verts = self.orig_body_verts if self.orig_body_verts is not None else self.ref_body_verts
        self.bind_indices, self.bind_weights = compute_surface_binding(bind_source_verts, self.all_base_vertices, k=8)

        if self.preset_body_delta is not None and len(self.preset_body_delta) == len(bind_source_verts):
            neighbor_preset = self.preset_body_delta[self.bind_indices]
            raw_preset_delta = np.einsum('ij,ijk->ik', self.bind_weights, neighbor_preset)
            raw_preset_delta = smooth_outfit_deltas(self.all_base_vertices, raw_preset_delta)
            self.preset_outfit_delta = self._stitch_deltas_by_ranges(self.all_base_vertices, raw_preset_delta, self.geom_vert_ranges)
        else:
            self.preset_outfit_delta = None

        if self.ref_body_actor is not None:
            self.plotter_morphed.remove_actor(self.ref_body_actor)

        masked_faces = self._build_masked_body_faces()
        self.ref_body_pv_mesh = pv.PolyData(self.ref_body_verts.copy(), masked_faces)
        self.ref_body_seam_groups = apply_smooth_normals(self.ref_body_pv_mesh)
        self.ref_body_actor = self.plotter_morphed.add_mesh(
            self.ref_body_pv_mesh, color="#d6b2a1", smooth_shading=True,
            specular=0.22, specular_power=20, diffuse=0.85, ambient=0.12,
            show_edges=False
        )
        self.ref_body_actor.SetVisibility(self.chk_show_body.isChecked())
        self.chk_show_body.setEnabled(True)

    def _capture_camera_state(self):
        """Captures current camera position, focal point, and view-up vector."""
        if self.base_pv_mesh is None:
            return None
        return list(self.plotter_base.camera_position)

    def _restore_camera_state(self, cam_state):
        """Restores previously captured camera angle and distance to both viewports."""
        if not cam_state:
            self.reset_camera_view()
            return
        pos, foc, up = cam_state
        for plotter in (self.plotter_base, self.plotter_morphed):
            cam = plotter.camera
            cam.SetPosition(*pos)
            cam.SetFocalPoint(*foc)
            cam.SetViewUp(*up)
            plotter.reset_camera_clipping_range()
        self._sync_gizmo_camera()
        self.plotter_base.render()
        self.plotter_morphed.render()

    def reset_camera_view(self):
        """Resets the camera to the default front T-pose view for all races (including wide-armed Dwarves)."""
        if self.base_pv_mesh is None:
            return

        ref_pts = self.ref_body_verts if (self.ref_body_verts is not None and len(self.ref_body_verts) > 0) else self.base_pv_mesh.points
        p_min = np.percentile(ref_pts, 1, axis=0)
        p_max = np.percentile(ref_pts, 99, axis=0)
        extents = p_max - p_min
        center = tuple(float(x) for x in (0.5 * (p_min + p_max)))
        height_axis = 1 if extents[1] >= extents[2] else 2
        dist = float(np.max(extents)) * 3.6

        if height_axis == 1:
            cam_pos = (center[0], center[1], center[2] - dist)
            up_vec = (0.0, 1.0, 0.0)
        else:
            cam_pos = (center[0], center[1] + dist, center[2])
            up_vec = (0.0, 0.0, 1.0)

        for plotter in (self.plotter_base, self.plotter_morphed):
            cam = plotter.camera
            cam.SetFocalPoint(*center)
            cam.SetPosition(*cam_pos)
            cam.SetViewUp(*up_vec)
            plotter.reset_camera_clipping_range()

        self._sync_gizmo_camera()
        self.plotter_base.render()
        self.plotter_morphed.render()


# ==============================================================================
# ==================== ЧАСТЬ 29: ПОИСК ИСХОДНОГО БАЗОВОГО ТЕЛА =================
# ==============================================================================
    def _resolve_original_base_body(self, body_path, render_verts, all_verts, body_ranges=None):
        """Finds the un-morphed base body in Base_Bodies when a '_PRESET_' file is selected and computes preset deltas."""
        self.orig_body_file = body_path
        self.orig_body_verts = render_verts
        self.orig_body_all_verts = all_verts
        self.orig_body_ranges = list(body_ranges) if body_ranges else []
        self.preset_body_delta = None
        self.preset_body_all_delta = None
        self.preset_outfit_delta = None

        fname = os.path.basename(body_path)
        stem, _ = os.path.splitext(fname)
        m = re.search(r'_PRESET_', stem, flags=re.IGNORECASE)
        if not m:
            return

        orig_stem = stem[:m.start()]
        search_dirs = [
            os.path.join(get_app_dir(), "Base_Bodies"),
            os.path.dirname(body_path)
        ]

        candidate = ""
        for s_dir in search_dirs:
            if not os.path.isdir(s_dir):
                continue
            for ext_try in (".gr2", ".dae"):
                direct = os.path.join(s_dir, orig_stem + ext_try)
                if os.path.exists(direct):
                    candidate = direct
                    break
            if candidate:
                break
            for f in os.listdir(s_dir):
                if os.path.splitext(f)[0].upper() == orig_stem.upper() and f.lower().endswith((".gr2", ".dae")):
                    candidate = os.path.join(s_dir, f)
                    break
            if candidate:
                break

        if candidate and os.path.exists(candidate) and os.path.abspath(candidate) != os.path.abspath(body_path):
            try:
                orig_render, _, orig_all, orig_ranges = parse_dae_data(resolve_to_dae_path(candidate))
                if len(orig_render) == len(render_verts):
                    self.orig_body_file = candidate
                    self.orig_body_verts = orig_render
                    self.preset_body_delta = render_verts - orig_render
                    self.preset_body_delta[np.abs(self.preset_body_delta) < 1e-5] = 0.0
                if len(orig_all) == len(all_verts):
                    self.orig_body_all_verts = orig_all
                    self.orig_body_ranges = list(orig_ranges) if orig_ranges else self.orig_body_ranges
                    self.preset_body_all_delta = all_verts - orig_all
                    self.preset_body_all_delta[np.abs(self.preset_body_all_delta) < 1e-5] = 0.0
            except Exception:
                pass


# ==============================================================================
# ==================== ЧАСТЬ 30: JSON ПРЕСЕТА И АВТОЗАГРУЗКА МОРФОВ ============
# ==============================================================================
    def _apply_preset_corrections_from_json(self, body_path):
        """
        Loads Axis Correction (offset, scale) and baked preset weights from a matching .json file.
        Keeps UI sliders at 0% when the preset mesh is already baked so sliders act as relative adjustments
        without duplicating the preset deformation.
        """
        if not body_path:
            return

        json_path = os.path.splitext(body_path)[0] + ".json"
        if not os.path.exists(json_path):
            return

        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            morph_settings = data.get("morph_corrections", {})
            if not isinstance(morph_settings, dict):
                raise ValueError("Invalid JSON structure: 'morph_corrections' must be an object.")

            morph_by_name = {m['name']: m for m in self.morphs}
            missing_sliders = []
            is_baked_preset = self.preset_body_delta is not None

            for morph_name, cfg in morph_settings.items():
                if morph_name not in morph_by_name:
                    missing_sliders.append(morph_name)
                    continue

                if not isinstance(cfg, dict):
                    raise ValueError(f"Invalid settings format for morph '{morph_name}' in preset JSON.")

                offset = cfg.get("offset", [0.0, 0.0, 0.0])
                scale = cfg.get("scale", [1.0, 1.0, 1.0])
                preset_weight = float(cfg.get("weight", cfg.get("value", 0.0) / 100.0))

                if not isinstance(offset, list) or not isinstance(scale, list) or len(offset) != 3 or len(scale) != 3:
                    raise ValueError(f"Invalid vector length for morph '{morph_name}' in preset JSON.")

                m_entry = morph_by_name[morph_name]
                m_entry['offset'] = np.array(offset, dtype=np.float64)
                m_entry['scale'] = np.array(scale, dtype=np.float64)
                m_entry['preset_weight'] = preset_weight if is_baked_preset else 0.0
                m_entry['preset_base_value'] = 0

                ui_val = 0 if is_baked_preset else int(round(cfg.get("value", preset_weight * 100.0)))

                m_entry['slider'].blockSignals(True)
                m_entry['slider'].setValue(max(-25, min(100, ui_val)))
                m_entry['slider'].blockSignals(False)

                m_entry['spinbox'].blockSignals(True)
                m_entry['spinbox'].setValue(ui_val)
                m_entry['spinbox'].blockSignals(False)

                self._update_morph_transform_label(m_entry)

                has_correction = np.any(m_entry['offset'] != 0.0) or np.any(m_entry['scale'] != 1.0)
                if has_correction and m_entry.get('drawer_btn') is not None:
                    m_entry['drawer_btn'].setChecked(True)

            if missing_sliders:
                raise KeyError(
                    "Preset JSON references morph sliders that are missing in Morph_Sliders:\n- "
                    + "\n- ".join(missing_sliders)
                )

        except KeyError as e:
            QMessageBox.warning(self, "Preset Slider Mismatch", str(e).strip("'\""))
        except Exception as e:
            QMessageBox.critical(self, "Preset JSON Load Error", f"Failed to load '{os.path.basename(json_path)}':\n{e}")

    def auto_load_morphs(self, prefix_name):
        """Automatically loads all matching .gr2 morphs from Morph_Sliders matching up to the 2nd underscore inclusive."""
        script_dir = get_app_dir()
        morph_dir = os.path.join(script_dir, "Morph_Sliders")
        if not os.path.isdir(morph_dir):
            return

        prefix = _extract_race_gender_prefix(prefix_name)
        load_errors = []
        for filename in sorted(os.listdir(morph_dir)):
            if not filename.lower().endswith(".gr2"):
                continue
            if not filename.upper().startswith(prefix):
                continue

            morph_path = os.path.join(morph_dir, filename)
            if not os.path.isfile(morph_path):
                continue
            if os.path.abspath(morph_path) in (
                os.path.abspath(self.ref_body_file),
                os.path.abspath(self.orig_body_file)
            ):
                continue

            before_cnt = len(self.morphs)
            try:
                self.add_morph_file(morph_path, silent=True)
                if len(self.morphs) == before_cnt:
                    load_errors.append(f"{filename}: skipped (vertex count or submesh mismatch)")
            except Exception as ex:
                load_errors.append(f"{filename}: {ex}")

        if not self.morphs and load_errors:
            show_copyable_error(
                self,
                "Morph Sliders Diagnostic",
                f"Folder: {morph_dir} (prefix: {prefix}, format: .gr2)\n"
                f"Base body render verts: {len(self.base_vertices) if self.base_vertices is not None else 0}\n"
                f"Base body all verts: {len(self.all_base_vertices) if self.all_base_vertices is not None else 0}\n\n"
                + "\n".join(load_errors)
            )


# ==============================================================================
# ==================== ЧАСТЬ 31: ЗАХВАТ И ВОССТАНОВЛЕНИЕ СЛАЙДЕРОВ ============
# ==============================================================================
    def _capture_current_morph_state(self):
        """Captures current slider values, offsets, scales, and preset weights before reloading UI cards."""
        state = {}
        for m in self.morphs:
            state[m['name']] = {
                'value': int(m['spinbox'].value()),
                'offset': m['offset'].copy(),
                'scale': m['scale'].copy(),
                'preset_weight': float(m.get('preset_weight', 0.0)),
                'preset_base_value': int(m.get('preset_base_value', 0))
            }
        return state

    def _restore_morph_state(self, saved_state):
        """Restores previously captured slider values and Axis Correction onto active morph cards."""
        if not saved_state:
            return

        for m in self.morphs:
            st = saved_state.get(m['name'])
            if not st:
                continue

            val = st['value']
            m['offset'] = st['offset'].copy()
            m['scale'] = st['scale'].copy()
            m['preset_weight'] = st['preset_weight']
            m['preset_base_value'] = st['preset_base_value']

            m['slider'].blockSignals(True)
            m['slider'].setValue(max(-25, min(100, val)))
            m['slider'].blockSignals(False)

            m['spinbox'].blockSignals(True)
            m['spinbox'].setValue(val)
            m['spinbox'].blockSignals(False)

            self._update_morph_transform_label(m)

            has_correction = np.any(m['offset'] != 0.0) or np.any(m['scale'] != 1.0)
            if has_correction and m.get('drawer_btn') is not None:
                m['drawer_btn'].setChecked(True)


# ==============================================================================
# ==================== ЧАСТЬ 32: ПРОВЕРКА ИЗМЕНЕНИЙ И РЕНДЕР 3D-МЕША ==========
# ==============================================================================
    def _mark_current_state_as_saved(self):
        """Stores a snapshot of slider values and Axis Correction as the clean saved state."""
        snap = {}
        for m in self.morphs:
            snap[m['name']] = {
                'value': int(m['spinbox'].value()),
                'offset': np.round(m['offset'], 6).copy(),
                'scale': np.round(m['scale'], 6).copy()
            }
        self._saved_morph_snapshot = snap

    def _has_unsaved_preset_changes(self):
        """Returns True if sliders or Axis Correction differ from the loaded/saved preset state."""
        if not self.morphs:
            return False

        for m in self.morphs:
            val = int(m['spinbox'].value())
            cur_off = np.round(m['offset'], 6)
            cur_scl = np.round(m['scale'], 6)

            saved = self._saved_morph_snapshot.get(m['name'])
            if saved is None:
                if val != 0 or np.any(cur_off != 0.0) or np.any(cur_scl != 1.0):
                    return True
            else:
                if (
                    val != saved['value']
                    or not np.array_equal(cur_off, saved['offset'])
                    or not np.array_equal(cur_scl, saved['scale'])
                ):
                    return True
        return False

    def _ensure_preset_saved_before_export(self):
        """Prompts to save unsaved body/preset changes before exporting outfits. Returns True to proceed."""
        if not self._has_unsaved_preset_changes():
            return True

        reply = QMessageBox.question(
            self,
            "Unsaved Body / Preset Changes",
            "Current body sliders or Axis Correction settings have not been saved as a preset.\n\n"
            "Would you like to save them as a new preset before exporting outfits?",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.Yes
        )

        if reply == QMessageBox.Cancel:
            return False
        if reply == QMessageBox.Yes:
            return bool(self.save_preset())
        return True

    def _render_target_mesh(self, color_hex):
        """Initializes left and right 3D viewports for the currently active target mesh."""
        show_edges = self.chk_edges.isChecked()
        self.active_mesh_color = color_hex
        self._hover_guide_actor = None

        self.plotter_base.clear()
        self.base_pv_mesh = pv.PolyData(self.base_vertices.copy(), self.faces)
        self.seam_groups = apply_smooth_normals(self.base_pv_mesh)
        self.base_actor = self.plotter_base.add_mesh(
            self.base_pv_mesh, color="#cfa997", smooth_shading=True,
            specular=0.22, specular_power=20, diffuse=0.85, ambient=0.12,
            show_edges=show_edges, edge_color="#444444"
        )
        setup_camera_lighting(self.plotter_base)

        self.plotter_morphed.clear()
        self.morphed_pv_mesh = pv.PolyData(self.base_vertices.copy(), self.faces)
        apply_smooth_normals(self.morphed_pv_mesh, self.seam_groups)
        self.morphed_actor = self.plotter_morphed.add_mesh(
            self.morphed_pv_mesh, color=color_hex, smooth_shading=True,
            specular=0.22, specular_power=20, diffuse=0.85, ambient=0.12,
            show_edges=show_edges, edge_color="#444444"
        )
        setup_camera_lighting(self.plotter_morphed)
        self._add_morphed_axes()


# ==============================================================================
# ==================== ЧАСТЬ 33: ЗАГРУЗКА ФАЙЛОВ ТЕЛА И ОДЕЖДЫ =================
# ==============================================================================
    def load_body_type_file(self, path, refresh_outfits=True, preserved_state=None, preserve_camera=False):
        """Loads a reference body or preset from Base_Bodies / Morph_Presets as the active morphable mesh."""
        try:
            saved_cam = self._capture_camera_state() if preserve_camera else None
            dae_path = resolve_to_dae_path(path)
            render_verts, faces, all_verts, geom_ranges = parse_dae_data(dae_path)
            self.ref_body_file = path
            self.ref_body_verts = render_verts
            self.ref_body_all_verts = all_verts
            self.ref_body_faces = faces
            self.ref_body_seam_groups = None
            self.ref_body_pv_mesh = None
            self.ref_body_actor = None
            self.bind_indices = None
            self.bind_weights = None

            self._resolve_original_base_body(path, render_verts, all_verts, geom_ranges)

            self.base_file = path
            self.base_vertices = render_verts
            self.all_base_vertices = all_verts
            self.geom_vert_ranges = geom_ranges
            self.faces = faces

            self.chk_show_body.setEnabled(False)

            self.morphs.clear()
            while self.sliders_layout.count():
                item = self.sliders_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()

            ref_name = os.path.splitext(os.path.basename(path))[0]

            if refresh_outfits:
                self._populate_outfits(ref_name)

            self._render_target_mesh("#d6b2a1")
            if preserve_camera and saved_cam:
                self._restore_camera_state(saved_cam)
            else:
                self.reset_camera_view()

            self.auto_load_morphs(ref_name)
            self._apply_preset_corrections_from_json(path)
            if preserved_state:
                self._restore_morph_state(preserved_state)
            else:
                self._mark_current_state_as_saved()
            self.update_mesh()
        except Exception as e:
            show_copyable_error(self, "Load Body Error", e)

    def load_outfit_file(self, path):
        """Loads an outfit from Base_Outfit, binds it to the body, and preserves sliders and camera."""
        if not self.ref_body_file or self.ref_body_verts is None:
            QMessageBox.warning(self, "Warning", "Please select a body-type first!")
            return

        try:
            saved_state = self._capture_current_morph_state()
            saved_cam = self._capture_camera_state()
            dae_path = resolve_to_dae_path(path)
            render_verts, faces, all_verts, geom_ranges = parse_dae_data(dae_path)
            self.base_file = path
            self.base_vertices = render_verts
            self.all_base_vertices = all_verts
            self.geom_vert_ranges = geom_ranges
            self.faces = faces

            self.ref_body_pv_mesh = None
            self.ref_body_actor = None

            self.morphs.clear()
            while self.sliders_layout.count():
                item = self.sliders_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()

            self._render_target_mesh("#5c7fa3")
            self._bind_outfit_to_ref_body()
            self._restore_camera_state(saved_cam)

            ref_name = os.path.splitext(os.path.basename(self.ref_body_file))[0]
            self.auto_load_morphs(ref_name)
            self._apply_preset_corrections_from_json(self.ref_body_file)
            self._restore_morph_state(saved_state)
            self.update_mesh()
        except NoPolygonMeshError:
            QMessageBox.information(
                self,
                "Skeleton / Proxy File (No 3D Mesh)",
                f"The selected file '{os.path.basename(path)}' contains only skeleton bones or physics proxies "
                f"without polygon triangles.\n\n"
                f"It is automatically skipped during batch exports and does not require morphing."
            )
            self.cmb_outfit.blockSignals(True)
            self.cmb_outfit.setCurrentIndex(0)
            self.cmb_outfit.blockSignals(False)
        except Exception as e:
            show_copyable_error(self, "Load Outfit Error", e)

    def toggle_edges(self):
        """Toggles wireframe edge visibility on both models."""
        show_edges = self.chk_edges.isChecked()
        for actor, plotter in [(self.base_actor, self.plotter_base), (self.morphed_actor, self.plotter_morphed)]:
            if actor is not None:
                actor.GetProperty().SetEdgeVisibility(show_edges)
                plotter.render()


# ==============================================================================
# ==================== ЧАСТЬ 34: ОБРАБОТЧИКИ СЛАЙДЕРА И СБРОСА МОРФА ===========
# ==============================================================================
    def _update_morph_transform_label(self, morph_entry):
        """Updates the offset and scale status line inside a morph card."""
        _, oy, oz = morph_entry['offset'] * 1000.0
        sx, sy, sz = morph_entry['scale'] * 100.0
        morph_entry['offset_label'].setText(
            f"Shift: Y:{oy:+.1f} Z:{oz:+.1f} mm | Scale: X:{sx:.0f}% Y:{sy:.0f}% Z:{sz:.0f}%"
        )

    def _adjust_morph_offset(self, morph_entry, axis, step_mm):
        """Adjusts the compensation shift of a morph along the selected axis (1: Y, 2: Z)."""
        if axis not in (1, 2):
            return
        morph_entry['offset'][axis] += step_mm / 1000.0
        self._update_morph_transform_label(morph_entry)
        self.update_mesh()

    def _adjust_morph_scale(self, morph_entry, axis, step_pct):
        """Adjusts the scaling factor of a morph along the selected axis (0: X, 1: Y, 2: Z, step in percent)."""
        morph_entry['scale'][axis] = max(0.10, morph_entry['scale'][axis] + step_pct / 100.0)
        self._update_morph_transform_label(morph_entry)
        self.update_mesh()

    def _toggle_morph_drawer(self, checked, btn_toggle, drawer_widget):
        """Expands or collapses the axis correction drawer."""
        drawer_widget.setVisible(checked)
        arrow = "▼" if checked else "▶"
        btn_toggle.setText(f"{arrow} Axis Correction (Shift / Scale)")

    def _on_morph_slider_changed(self, morph_entry, value):
        """Synchronizes the spinbox with the slider and updates the 3D mesh."""
        spin = morph_entry['spinbox']
        spin.blockSignals(True)
        spin.setValue(value)
        spin.blockSignals(False)
        self.update_mesh()

    def _on_morph_spinbox_changed(self, morph_entry, value):
        """Synchronizes the slider (clamped to -25..100) with manual spinbox input and updates the 3D mesh."""
        slider = morph_entry['slider']
        slider.blockSignals(True)
        slider.setValue(max(-25, min(100, value)))
        slider.blockSignals(False)
        self.update_mesh()

    def _reset_morph_axis(self, morph_entry):
        """Prompts for confirmation and resets only Axis Correction (shift and scale) for a morph."""
        reply = QMessageBox.question(
            self, "Confirm Axis Reset",
            f"Reset Axis Correction (shift and scale) for '{morph_entry['name']}' to default?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        morph_entry['offset'] = np.zeros(3, dtype=np.float64)
        morph_entry['scale'] = np.ones(3, dtype=np.float64)
        self._update_morph_transform_label(morph_entry)
        self.update_mesh()

    def _reset_single_morph(self, morph_entry):
        """Prompts for confirmation and resets a single morph slider, spinbox, offset, and scale."""
        reply = QMessageBox.question(
            self, "Confirm Morph Reset",
            f"Reset '{morph_entry['name']}' (value, shift, and scale) to default?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        morph_entry['offset'] = np.zeros(3, dtype=np.float64)
        morph_entry['scale'] = np.ones(3, dtype=np.float64)
        morph_entry['preset_weight'] = 0.0
        self._update_morph_transform_label(morph_entry)
        if morph_entry.get('drawer_btn') is not None:
            morph_entry['drawer_btn'].setChecked(False)

        morph_entry['slider'].blockSignals(True)
        morph_entry['slider'].setValue(0)
        morph_entry['slider'].blockSignals(False)

        morph_entry['spinbox'].blockSignals(True)
        morph_entry['spinbox'].setValue(0)
        morph_entry['spinbox'].blockSignals(False)

        self.update_mesh()


# ==============================================================================
# ==================== ЧАСТЬ 35: ТЕПЛОВАЯ КАРТА ПОДСВЕТКИ =====================
# ==============================================================================
    def _clear_hover_highlight(self):
        """Removes vertex color heatmap and axis guide arrow from the morphed viewport."""
        self._hovered_morph = None
        self._hovered_axis_info = None

        if self._hover_guide_actor is not None:
            try:
                self.plotter_morphed.remove_actor(self._hover_guide_actor)
            except Exception:
                pass
            self._hover_guide_actor = None

        if self.morphed_pv_mesh is not None and self.morphed_actor is not None:
            if '_hover_rgba' in self.morphed_pv_mesh.point_data:
                del self.morphed_pv_mesh.point_data['_hover_rgba']
            mapper = self.morphed_actor.GetMapper()
            mapper.ScalarVisibilityOff()
            self.plotter_morphed.render()

    def _apply_hover_highlight(self, morph_entry, axis_info=None):
        """Highlights affected vertices in bright green and renders directional/scale arrows outside the mesh."""
        if self.morphed_pv_mesh is None or self.morphed_actor is None:
            return

        self._hovered_morph = morph_entry
        self._hovered_axis_info = axis_info

        if self._hover_guide_actor is not None:
            try:
                self.plotter_morphed.remove_actor(self._hover_guide_actor)
            except Exception:
                pass
            self._hover_guide_actor = None

        prim_inf = morph_entry.get('primary_influence')
        if prim_inf is None or len(prim_inf) != self.morphed_pv_mesh.n_points:
            return

        weights = prim_inf.copy()

        if axis_info is not None and axis_info.get('mode') == 'scale':
            ax = axis_info['axis']
            pivot = morph_entry['pivot']
            pts = self.morphed_pv_mesh.points
            axis_dist = np.abs(pts[:, ax] - pivot[ax])
            max_d = np.max(axis_dist)
            if max_d > 1e-6:
                weights = weights * (axis_dist / max_d)
                max_w = np.max(weights)
                if max_w > 1e-6:
                    weights = weights / max_w

        base_hex = self.active_mesh_color.lstrip('#')
        base_rgb = np.array([int(base_hex[i:i+2], 16) for i in (0, 2, 4)], dtype=np.float32)
        accent_rgb = np.array([57, 255, 20], dtype=np.float32)

        t = np.clip(weights, 0.0, 1.0)[:, np.newaxis]
        rgb = (base_rgb * (1.0 - t) + accent_rgb * t).astype(np.uint8)
        alpha = np.full((len(rgb), 1), 255, dtype=np.uint8)
        rgba = np.hstack([rgb, alpha])

        self.morphed_pv_mesh.point_data['_hover_rgba'] = rgba
        mapper = self.morphed_actor.GetMapper()
        mapper.SetScalarModeToUsePointData()
        mapper.SelectColorArray('_hover_rgba')
        mapper.SetColorModeToDirectScalars()
        mapper.ScalarVisibilityOn()

        if axis_info is not None:
            self._render_hover_axis_guide(morph_entry, axis_info)

        self.plotter_morphed.render()


# ==============================================================================
# ==================== ЧАСТЬ 36: 3D-СТРЕЛКИ ОСЕЙ И EVENT FILTER ================
# ==============================================================================
    def _render_hover_axis_guide(self, morph_entry, axis_info):
        """Renders shift or double scale guide arrows at true chest height, 1.4x base depth in front, and 2.5x larger."""
        ax = axis_info['axis']
        mode = axis_info['mode']
        sign = axis_info.get('sign', 1.0)
        axis_colors = ['#ff4d4d', '#4dff88', '#4da6ff']
        vec = np.zeros(3, dtype=np.float64)
        vec[ax] = 1.0

        ref_pts = self.ref_body_verts if (self.ref_body_verts is not None and len(self.ref_body_verts) > 0) else self.morphed_pv_mesh.points
        p_min = np.percentile(ref_pts, 1, axis=0)
        p_max = np.percentile(ref_pts, 99, axis=0)
        extents = p_max - p_min

        height_axis = 1 if extents[1] >= extents[2] else 2
        depth_axis = 2 if height_axis == 1 else 1
        width_axis = 3 - height_axis - depth_axis
        front_sign = -1.0 if height_axis == 1 else 1.0

        base_depth = max(1e-4, float(extents[depth_axis]))

        guide_origin = np.zeros(3, dtype=np.float64)
        guide_origin[width_axis] = 0.5 * (p_min[width_axis] + p_max[width_axis])
        h_feet = p_min[height_axis]
        h_head = p_max[height_axis]
        guide_origin[height_axis] = h_feet + 0.72 * (h_head - h_feet)

        m_bounds = self.morphed_pv_mesh.bounds
        front_edge = m_bounds[2 * depth_axis] if front_sign < 0 else m_bounds[2 * depth_axis + 1]
        guide_origin[depth_axis] = front_edge + front_sign * (1.4 * base_depth)

        if mode == 'shift':
            arrow = pv.Arrow(
                start=guide_origin,
                direction=vec * sign,
                tip_length=0.3,
                tip_radius=0.08,
                shaft_radius=0.025,
                scale=0.45
            )
            self._hover_guide_actor = self.plotter_morphed.add_mesh(arrow, color=axis_colors[ax], reset_camera=False)
        elif mode == 'scale':
            arrow_len = 0.30
            gap = 0.0375
            if sign > 0:
                arrow_pos = pv.Arrow(
                    start=guide_origin + vec * gap,
                    direction=vec,
                    tip_length=0.38,
                    tip_radius=0.11,
                    shaft_radius=0.032,
                    scale=arrow_len
                )
                arrow_neg = pv.Arrow(
                    start=guide_origin - vec * gap,
                    direction=-vec,
                    tip_length=0.38,
                    tip_radius=0.11,
                    shaft_radius=0.032,
                    scale=arrow_len
                )
            else:
                arrow_pos = pv.Arrow(
                    start=guide_origin + vec * (gap + arrow_len),
                    direction=-vec,
                    tip_length=0.38,
                    tip_radius=0.11,
                    shaft_radius=0.032,
                    scale=arrow_len
                )
                arrow_neg = pv.Arrow(
                    start=guide_origin - vec * (gap + arrow_len),
                    direction=vec,
                    tip_length=0.38,
                    tip_radius=0.11,
                    shaft_radius=0.032,
                    scale=arrow_len
                )
            double_arrow = arrow_pos.merge(arrow_neg)
            self._hover_guide_actor = self.plotter_morphed.add_mesh(double_arrow, color=axis_colors[ax], reset_camera=False)

    def eventFilter(self, obj, event):
        """Triggers 3D highlight when hovering over morph cards or Axis Correction buttons."""
        etype = event.type()
        if etype == QEvent.Enter:
            m_entry = obj.property("morph_entry")
            if m_entry is not None:
                axis_info = obj.property("axis_info")
                self._apply_hover_highlight(m_entry, axis_info)
        elif etype == QEvent.Leave:
            if obj.property("is_morph_card"):
                self._clear_hover_highlight()
            elif obj.property("axis_info") is not None and self._hovered_morph is not None:
                self._apply_hover_highlight(self._hovered_morph, None)
        return super().eventFilter(obj, event)


# ==============================================================================
# ==================== ЧАСТЬ 37: ВЫРАВНИВАНИЕ МОРФОВ ПО UV ====================
# ==============================================================================
    def _align_morph_to_base_submeshes(self, base_verts, base_ranges, target_verts, target_ranges):
        """
        Matches target morph vertices to base body submeshes when exact 1:1 vertex order is preserved.
        Returns None if vertex counts or internal ordering were altered (triggering UV-guided transfer).
        """
        if base_verts is None or target_verts is None:
            return None
        if len(base_verts) != len(target_verts) or len(base_ranges) != len(target_ranges):
            return None

        used = set()
        aligned = np.empty_like(target_verts)

        for b_s, b_e, _ in base_ranges:
            b_chunk = base_verts[b_s:b_e]
            b_len = len(b_chunk)
            b_center = np.mean(b_chunk, axis=0)

            best_idx = None
            best_dist = float('inf')
            for t_idx, (t_s, t_e, _) in enumerate(target_ranges):
                if t_idx in used or (t_e - t_s) != b_len:
                    continue
                t_center = np.mean(target_verts[t_s:t_e], axis=0)
                d = float(np.linalg.norm(b_center - t_center))
                if d < best_dist:
                    best_dist = d
                    best_idx = t_idx

            if best_idx is None:
                return None

            used.add(best_idx)
            t_s, t_e, _ = target_ranges[best_idx]
            t_chunk = target_verts[t_s:t_e]

            raw_delta = t_chunk - b_chunk
            if np.percentile(np.linalg.norm(raw_delta, axis=1), 95) > 0.25:
                return None

            aligned[b_s:b_e] = t_chunk

        return aligned

    def _compute_safe_primary_delta(self, base_primary, target_primary, base_uvs=None, target_uvs=None):
        """
        Computes exact Blender-faithful morph deltas when .gr2 vertex counts or indices differ:
        1) Untouched vertices (within 0.5mm of base) are strictly locked to 0.0 delta.
        2) Sculpted vertices are matched via invariant UV coordinates + damped 3D coordinates.
        """
        if len(base_primary) == len(target_primary):
            delta = target_primary - base_primary
            if np.percentile(np.linalg.norm(delta, axis=1), 95) <= 0.25:
                delta[np.abs(delta) < 1e-4] = 0.0
                return delta

        delta = np.zeros_like(base_primary)

        tree_3d = cKDTree(target_primary)
        dists_3d, _ = tree_3d.query(base_primary, k=1)
        moved_mask = dists_3d >= 5e-4
        if not np.any(moved_mask):
            return delta

        use_uv = (
            base_uvs is not None and target_uvs is not None
            and len(base_uvs) == len(base_primary) and len(target_uvs) == len(target_primary)
            and np.any(base_uvs != 0.0) and np.any(target_uvs != 0.0)
        )

        if use_uv:
            base_feat = np.hstack([base_uvs[moved_mask] * 10.0, base_primary[moved_mask] * 0.15])
            targ_feat = np.hstack([target_uvs * 10.0, target_primary * 0.15])
        else:
            base_feat = base_primary[moved_mask]
            targ_feat = target_primary

        k = min(4, len(targ_feat))
        tree_feat = cKDTree(targ_feat)
        f_dists, f_idx = tree_feat.query(base_feat, k=k)
        if k == 1:
            f_dists = f_dists[:, np.newaxis]
            f_idx = f_idx[:, np.newaxis]

        exact_uv_hit = f_dists[:, 0] < 1e-4
        raw_vecs = target_primary[f_idx] - base_primary[moved_mask][:, np.newaxis, :]
        weights = 1.0 / (f_dists ** 2 + 1e-8)
        weights /= np.sum(weights, axis=1, keepdims=True)
        moved_deltas = np.sum(raw_vecs * weights[:, :, np.newaxis], axis=1)
        moved_deltas[exact_uv_hit] = raw_vecs[exact_uv_hit, 0]

        delta[moved_mask] = moved_deltas
        delta[np.abs(delta) < 1e-4] = 0.0
        return delta

    def _get_cached_seam_groups_by_ranges(self, base_verts, geom_ranges, tol=1e-6):
        """Caches precomputed seam groups per submesh range for the currently loaded mesh."""
        cache_key = (id(base_verts), len(base_verts), tuple(geom_ranges) if geom_ranges else None, float(tol))
        cached = getattr(self, "_cached_seam_groups_entry", None)
        if cached is not None and cached[0] == cache_key:
            return cached[1]

        ranges = geom_ranges if geom_ranges else [(0, len(base_verts), True)]
        computed = []
        for start, end, _ in ranges:
            v_chunk = base_verts[start:end]
            groups = build_seam_groups(v_chunk, tol=float(tol)) if len(v_chunk) > 0 else []
            computed.append((start, end, groups))

        self._cached_seam_groups_entry = (cache_key, computed)
        return computed

    def _stitch_deltas_by_ranges(self, base_verts, deltas, geom_ranges, tol=1e-6):
        """Stitches duplicate seam vertices strictly inside each submesh range without mixing LODs."""
        if deltas is None or len(base_verts) != len(deltas) or len(base_verts) == 0:
            return deltas
        out = deltas.copy()
        for start, end, groups in self._get_cached_seam_groups_by_ranges(base_verts, geom_ranges, tol=tol):
            if not groups:
                continue
            d_chunk = out[start:end]
            for grp in groups:
                d_chunk[grp] = np.mean(d_chunk[grp], axis=0)
            out[start:end] = d_chunk
        return out


# ==============================================================================
# ==================== ЧАСТЬ 38: РАСЧЁТ ДЕЛЬТ МОРФА ===========================
# ==============================================================================
    def _get_cached_orig_body_uvs(self):
        """Caches parsed UV arrays of orig_body_file across multiple morph slider loads."""
        if not self.orig_body_file or not os.path.exists(self.orig_body_file):
            return None, None
        cached = getattr(self, "_cached_orig_uvs_entry", None)
        if cached is not None and cached[0] == self.orig_body_file:
            return cached[1], cached[2]
        try:
            _, _, _, _, base_render_uvs, base_all_uvs = parse_dae_data(
                resolve_to_dae_path(self.orig_body_file), return_uvs=True
            )
            self._cached_orig_uvs_entry = (self.orig_body_file, base_render_uvs, base_all_uvs)
            return base_render_uvs, base_all_uvs
        except Exception:
            return None, None

    def add_morph_file(self, path, silent=False):
        """Computes morph deltas relative to the un-morphed base body with UV-guided topology alignment."""
        try:
            dae_path = resolve_to_dae_path(path)
            target_render_verts, _, target_all_verts, target_ranges, target_render_uvs, target_all_uvs = parse_dae_data(dae_path, return_uvs=True)
            body_delta = None
            body_all_delta = None
            is_outfit_mode = (
                bool(self.ref_body_file)
                and os.path.abspath(self.base_file) != os.path.abspath(self.ref_body_file)
            )
            is_cloth_transfer = False

            orig_render = self.orig_body_verts if self.orig_body_verts is not None else self.ref_body_verts
            orig_all = self.orig_body_all_verts if self.orig_body_all_verts is not None else getattr(self, 'ref_body_all_verts', None)
            body_ranges = getattr(self, 'orig_body_ranges', None) or self.geom_vert_ranges

            base_render_uvs, _ = self._get_cached_orig_body_uvs()

            aligned_all = self._align_morph_to_base_submeshes(
                orig_all, body_ranges, target_all_verts, target_ranges
            )

            matched_target_primary = None
            matched_target_uvs = None
            if orig_render is not None:
                if len(target_render_verts) > 0:
                    matched_target_primary = target_render_verts
                    matched_target_uvs = target_render_uvs
                elif len(target_all_verts) > 0:
                    matched_target_primary = target_all_verts
                    matched_target_uvs = target_all_uvs

            if not is_outfit_mode and aligned_all is not None:
                all_delta = aligned_all - orig_all
                body_all_delta = all_delta.copy()
                chunks = [all_delta[s:e] for s, e, is_prim in body_ranges if is_prim]
                body_delta = np.vstack(chunks) if chunks else all_delta[:len(orig_render)]
            elif not is_outfit_mode and matched_target_primary is not None:
                primary_delta = self._compute_safe_primary_delta(
                    orig_render, matched_target_primary, base_render_uvs, matched_target_uvs
                )
                k = min(8, len(orig_render))
                tree_b = cKDTree(orig_render)
                dists_b, idx_map = tree_b.query(self.all_base_vertices, k=k)
                if k == 1:
                    dists_b = dists_b[:, np.newaxis]
                    idx_map = idx_map[:, np.newaxis]
                w_map = 1.0 / (dists_b ** 2 + 1e-5)
                w_map /= np.sum(w_map, axis=1, keepdims=True)
                all_delta = np.einsum('ij,ijk->ik', w_map, primary_delta[idx_map])
                body_all_delta = all_delta.copy()
                body_delta = primary_delta.copy()
            elif is_outfit_mode and aligned_all is not None:
                is_cloth_transfer = True
                body_all_delta = aligned_all - orig_all
                body_all_delta[np.abs(body_all_delta) < 1e-4] = 0.0
                chunks = [body_all_delta[s:e] for s, e, is_prim in body_ranges if is_prim]
                body_delta = np.vstack(chunks) if chunks else body_all_delta[:len(orig_render)]
                body_delta[np.abs(body_delta) < 1e-4] = 0.0
                neighbor_deltas = body_delta[self.bind_indices]
                all_delta = np.einsum('ij,ijk->ik', self.bind_weights, neighbor_deltas)
                all_delta = smooth_outfit_deltas(self.all_base_vertices, all_delta)
            elif is_outfit_mode and matched_target_primary is not None:
                is_cloth_transfer = True
                body_delta = self._compute_safe_primary_delta(
                    orig_render, matched_target_primary, base_render_uvs, matched_target_uvs
                )
                neighbor_deltas = body_delta[self.bind_indices]
                all_delta = np.einsum('ij,ijk->ik', self.bind_weights, neighbor_deltas)
                all_delta = smooth_outfit_deltas(self.all_base_vertices, all_delta)
            elif is_outfit_mode and len(target_all_verts) == len(self.all_base_vertices):
                all_delta = target_all_verts - self.all_base_vertices
            else:
                if not silent:
                    msg = (
                        f"Vertex count mismatch!\n"
                        f"Current model: {len(self.base_vertices)}, Morph: {len(target_render_verts)}"
                    )
                    QMessageBox.critical(self, "Topology Error", msg)
                return

            all_delta[np.abs(all_delta) < 1e-4] = 0.0
            all_delta = self._stitch_deltas_by_ranges(self.all_base_vertices, all_delta, self.geom_vert_ranges)

            mag = np.linalg.norm(all_delta, axis=1)
            max_mag = np.max(mag)
            if max_mag > 1e-6:
                influence = mag / max_mag
                pivot = np.average(self.all_base_vertices, axis=0, weights=influence)
            else:
                influence = np.zeros_like(mag)
                pivot = np.mean(self.all_base_vertices, axis=0)

            chunks = [influence[start:end] for start, end, is_prim in self.geom_vert_ranges if is_prim]
            primary_influence = np.concatenate(chunks) if chunks else influence

            morph_name = os.path.splitext(os.path.basename(path))[0]
            self._build_morph_card_ui(
                morph_name, all_delta, body_delta, body_all_delta,
                influence, primary_influence, pivot, is_cloth_transfer, is_outfit_mode
            )
        except Exception as e:
            if not silent:
                show_copyable_error(self, "Add Morph Error", e)
            else:
                print(f"[Morph Load Skipped] {os.path.basename(path)}: {e}")


# ==============================================================================
# ==================== ЧАСТЬ 39: UI КАРТОЧКИ МОРФА И ПОДСВЕТКА ================
# ==============================================================================
    def _build_morph_card_ui(
        self, morph_name, all_delta, body_delta, body_all_delta,
        influence, primary_influence, pivot, is_cloth_transfer, is_outfit_mode
    ):
        """Creates and attaches the slider card and optional Axis Correction drawer."""
        box = QFrame()
        box.setFrameShape(QFrame.StyledPanel)
        box.setProperty("is_morph_card", True)
        box.installEventFilter(self)
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(6, 6, 6, 6)
        box_layout.setSpacing(4)

        header_row = QHBoxLayout()
        header_row.setSpacing(4)
        lbl_title = QLabel(morph_name)
        lbl_title.setWordWrap(True)
        lbl_title.setStyleSheet("font-size: 13px; font-weight: bold;")

        spin_val = QSpinBox()
        spin_val.setRange(-200, 200)
        spin_val.setValue(0)
        spin_val.setSuffix("%")
        spin_val.setFixedWidth(72)
        spin_val.setStyleSheet("font-size: 12px; font-weight: bold;")

        btn_reset_morph = QPushButton("Reset slider")
        btn_reset_morph.setToolTip("Reset this morph to 0%")
        btn_reset_morph.setFixedHeight(24)
        btn_reset_morph.setStyleSheet("font-size: 11px; font-weight: normal; padding: 0px 6px;")

        header_row.addWidget(lbl_title, stretch=1)
        header_row.addWidget(spin_val)
        header_row.addWidget(btn_reset_morph)

        slider = QSlider(Qt.Horizontal)
        slider.setRange(-25, 100)
        slider.setValue(0)
        slider.setTickPosition(QSlider.TicksBelow)
        slider.setTickInterval(25)

        box_layout.addLayout(header_row)
        box_layout.addWidget(slider)

        lbl_offset = QLabel("Shift: Y:+0.0 Z:+0.0 mm | Scale: X:100% Y:100% Z:100%")
        lbl_offset.setStyleSheet("font-size: 10px; font-weight: normal; color: #555555;")

        morph_entry = {
            'name': morph_name,
            'delta': all_delta,
            'body_delta': body_delta,
            'body_all_delta': body_all_delta,
            'influence': influence,
            'primary_influence': primary_influence,
            'pivot': pivot,
            'offset': np.zeros(3, dtype=np.float64),
            'scale': np.ones(3, dtype=np.float64),
            'preset_weight': 0.0,
            'preset_base_value': 0,
            'offset_label': lbl_offset,
            'slider': slider,
            'spinbox': spin_val,
            'reset_btn': btn_reset_morph,
            'drawer_btn': None
        }

        box.setProperty("morph_entry", morph_entry)
        for w in (slider, spin_val, btn_reset_morph):
            w.setProperty("morph_entry", morph_entry)
            w.installEventFilter(self)

        slider.valueChanged.connect(lambda val, m=morph_entry: self._on_morph_slider_changed(m, val))
        spin_val.valueChanged.connect(lambda val, m=morph_entry: self._on_morph_spinbox_changed(m, val))
        btn_reset_morph.clicked.connect(lambda checked=False, m=morph_entry: self._reset_single_morph(m))

        if is_cloth_transfer or is_outfit_mode:
            btn_drawer = QPushButton("▶ Axis Correction (Shift / Scale)")
            btn_drawer.setCheckable(True)
            btn_drawer.setChecked(False)
            btn_drawer.setFixedHeight(20)
            btn_drawer.setStyleSheet(
                "font-size: 10px; font-weight: normal; text-align: left; padding: 1px 6px; color: #444444;"
            )
            btn_drawer.setProperty("morph_entry", morph_entry)
            btn_drawer.installEventFilter(self)

            drawer_widget = QWidget()
            drawer_layout = QVBoxLayout(drawer_widget)
            drawer_layout.setContentsMargins(0, 2, 0, 0)
            drawer_layout.setSpacing(3)

            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(2)
            grid.setVerticalSpacing(3)
            for col in range(6):
                grid.setColumnStretch(col, 1)

            btn_reset_axis = QPushButton("Reset Axis")
            btn_reset_axis.setToolTip("Reset only shift and scale for this morph")
            btn_reset_axis.setFixedHeight(19)
            btn_reset_axis.setMinimumWidth(0)
            btn_reset_axis.setStyleSheet("font-size: 9px; font-weight: normal; color: #7b241c; padding: 0px 2px;")
            btn_reset_axis.setProperty("morph_entry", morph_entry)
            btn_reset_axis.installEventFilter(self)
            btn_reset_axis.clicked.connect(lambda checked=False, m=morph_entry: self._reset_morph_axis(m))
            grid.addWidget(btn_reset_axis, 0, 0, 1, 2)

            for col, btn_text, ax_idx, step in [(2, "-Y", 1, -2.0), (3, "+Y", 1, 2.0), (4, "-Z", 2, -2.0), (5, "+Z", 2, 2.0)]:
                btn = QPushButton(btn_text)
                btn.setFixedHeight(19)
                btn.setMinimumWidth(0)
                btn.setStyleSheet("font-size: 9px; font-weight: normal; color: #222222; padding: 0px 1px;")
                btn.setProperty("morph_entry", morph_entry)
                btn.setProperty("axis_info", {'mode': 'shift', 'axis': ax_idx, 'sign': 1.0 if step > 0 else -1.0})
                btn.installEventFilter(self)
                btn.clicked.connect(lambda checked=False, m=morph_entry, a=ax_idx, s=step: self._adjust_morph_offset(m, a, s))
                grid.addWidget(btn, 0, col)

            for col, btn_text, ax_idx, step in [(0, "-SX", 0, -5.0), (1, "+SX", 0, 5.0), (2, "-SY", 1, -5.0), (3, "+SY", 1, 5.0), (4, "-SZ", 2, -5.0), (5, "+SZ", 2, 5.0)]:
                btn = QPushButton(btn_text)
                btn.setFixedHeight(19)
                btn.setMinimumWidth(0)
                btn.setStyleSheet("font-size: 9px; font-weight: normal; color: #1b4f72; padding: 0px 1px;")
                btn.setProperty("morph_entry", morph_entry)
                btn.setProperty("axis_info", {'mode': 'scale', 'axis': ax_idx, 'sign': 1.0 if step > 0 else -1.0})
                btn.installEventFilter(self)
                btn.clicked.connect(lambda checked=False, m=morph_entry, a=ax_idx, s=step: self._adjust_morph_scale(m, a, s))
                grid.addWidget(btn, 1, col)

            drawer_layout.addWidget(lbl_offset)
            drawer_layout.addLayout(grid)
            drawer_widget.setVisible(False)

            btn_drawer.toggled.connect(lambda checked, b=btn_drawer, w=drawer_widget: self._toggle_morph_drawer(checked, b, w))
            morph_entry['drawer_btn'] = btn_drawer
            box_layout.addWidget(btn_drawer)
            box_layout.addWidget(drawer_widget)

        self.sliders_layout.addWidget(box)
        self.morphs.append(morph_entry)


# ==============================================================================
# ==================== ЧАСТЬ 40: ПЕРЕСЧЁТ ВЕРШИН ОДЕЖДЫ И ТЕЛА =================
# ==============================================================================
    def _compute_current_all_vertices(self):
        """Computes final coordinates for all vertices in the active base file (including preset fit & all LODs)."""
        new_all = self.all_base_vertices.copy()
        if self.preset_outfit_delta is not None and len(self.preset_outfit_delta) == len(new_all):
            new_all += self.preset_outfit_delta

        for m in self.morphs:
            val = m['spinbox'].value()
            if val != 0:
                new_all += m['delta'] * (val / 100.0)

            effective_weight = (val / 100.0) + float(m.get('preset_weight', 0.0))
            corr_weight = abs(effective_weight)
            if corr_weight > 0.0:
                if np.any(m['scale'] != 1.0):
                    rel_pos = self.all_base_vertices - m['pivot']
                    scale_delta = rel_pos * (m['scale'] - 1.0)
                    new_all += (m['influence'][:, np.newaxis] * scale_delta) * corr_weight

                if np.any(m['offset'] != 0.0):
                    new_all += (m['influence'][:, np.newaxis] * m['offset']) * corr_weight

        return new_all

    def _compute_current_body_all_vertices(self, body_file_path):
        """Computes final coordinates for all vertices of the selected reference body (without outfit Axis Correction)."""
        ref_render_verts, _, ref_all_verts, _ = parse_dae_data(resolve_to_dae_path(body_file_path))
        new_body_all = ref_all_verts.copy()

        applied_exact = False
        for m in self.morphs:
            val = m['spinbox'].value()
            if val != 0 and m.get('body_all_delta') is not None and len(m['body_all_delta']) == len(new_body_all):
                new_body_all += m['body_all_delta'] * (val / 100.0)
                applied_exact = True

        if applied_exact:
            return new_body_all

        deformed_primary = ref_render_verts.copy()
        for m in self.morphs:
            val = m['spinbox'].value()
            if val != 0 and m.get('body_delta') is not None and len(m['body_delta']) == len(deformed_primary):
                deformed_primary += m['body_delta'] * (val / 100.0)

        if len(ref_all_verts) == len(deformed_primary):
            return deformed_primary

        primary_delta = deformed_primary - ref_render_verts
        idx_map, w_map = compute_surface_binding(ref_render_verts, ref_all_verts, k=8)
        all_body_delta = np.einsum('ij,ijk->ik', w_map, primary_delta[idx_map])
        return ref_all_verts + all_body_delta

    def _extract_primary_vertices(self, all_verts):
        """Extracts only primary mesh vertices from the full array for 3D rendering."""
        chunks = [all_verts[start:end] for start, end, is_prim in self.geom_vert_ranges if is_prim]
        return np.vstack(chunks) if chunks else all_verts


# ==============================================================================
# ==================== ЧАСТЬ 41: СОХРАНЕНИЕ ПРЕСЕТА (.GR2 + .JSON) ============
# ==============================================================================
    def save_preset(self):
        """Saves the modified reference body mesh (.gr2), slider positions, and Axis Correction (.json)."""
        body_path = self.cmb_preset.currentData() or self.cmb_body_type.currentData() or self.ref_body_file
        if not body_path or not os.path.exists(body_path):
            QMessageBox.warning(self, "Warning", "Please select a body-type first!")
            return False

        if not find_divine_exe() and not find_lslib_dll():
            QMessageBox.warning(
                self, "LSLib Required",
                "LSLib is required to save presets in .gr2 format.\n"
                "Please click 'Install LSLib (.gr2)' at the top of the panel first."
            )
            return False

        ref_name = os.path.splitext(os.path.basename(body_path))[0]
        base_prefix = re.split(r'_PRESET_', ref_name, flags=re.IGNORECASE)[0]
        preset_name, ok = QInputDialog.getText(
            self, "Save Body Preset",
            f"Enter custom name (will save BODY '{base_prefix}_PRESET_<name>.gr2' + .json):"
        )
        if not ok or not preset_name.strip():
            return False

        clean_custom = re.sub(r'[\\/*?:"<>|]', "_", preset_name.strip())
        if clean_custom.lower().endswith((".dae", ".gr2")):
            clean_custom = clean_custom[:-4]

        full_preset_name = f"{base_prefix}_PRESET_{clean_custom}"

        script_dir = get_app_dir()
        target_dir = os.path.join(script_dir, "Morph_Presets")

        try:
            os.makedirs(target_dir, exist_ok=True)
            out_path = os.path.join(target_dir, f"{full_preset_name}.gr2")
            json_out_path = os.path.join(target_dir, f"{full_preset_name}.json")

            if os.path.exists(out_path) or os.path.exists(json_out_path):
                reply = QMessageBox.question(
                    self, "File Exists",
                    f"Preset '{full_preset_name}' already exists. Overwrite it?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No
                )
                if reply != QMessageBox.Yes:
                    return False

            body_all = self._compute_current_body_all_vertices(body_path)
            src_body_dae = resolve_to_dae_path(body_path)

            template_gr2 = None
            if self.orig_body_file and self.orig_body_file.lower().endswith(".gr2") and os.path.exists(self.orig_body_file):
                template_gr2 = self.orig_body_file
            elif body_path.lower().endswith(".gr2") and os.path.exists(body_path):
                template_gr2 = body_path

            patched_ok = False
            if template_gr2:
                _, _, template_all, _ = parse_dae_data(resolve_to_dae_path(template_gr2))
                if len(template_all) == len(body_all):
                    patched_ok = patch_gr2_vertices_direct(template_gr2, out_path, template_all, body_all)

            if not patched_ok:
                tmp_dae = os.path.join(target_dir, f"{full_preset_name}_tmp.dae")
                save_modified_dae(src_body_dae, tmp_dae, body_all)
                try:
                    run_divine_convert(tmp_dae, out_path, conform_gr2=template_gr2)
                finally:
                    if os.path.exists(tmp_dae):
                        try:
                            os.remove(tmp_dae)
                        except OSError:
                            pass

            morph_corrections = {}
            for m in self.morphs:
                val = m['spinbox'].value()
                effective_w = (val / 100.0) + float(m.get('preset_weight', 0.0))
                has_offset = bool(np.any(m['offset'] != 0.0))
                has_scale = bool(np.any(m['scale'] != 1.0))

                if abs(effective_w) > 1e-6 or has_offset or has_scale:
                    morph_corrections[m['name']] = {
                        "value": int(round(effective_w * 100.0)),
                        "weight": round(float(effective_w), 4),
                        "offset": [round(float(x), 6) for x in m['offset']],
                        "scale": [round(float(x), 6) for x in m['scale']]
                    }

            preset_payload = {
                "preset_name": full_preset_name,
                "base_body": base_prefix,
                "morph_corrections": morph_corrections
            }
            with open(json_out_path, "w", encoding="utf-8") as f:
                json.dump(preset_payload, f, indent=4, ensure_ascii=False)

            self.ref_body_file = out_path
            self._populate_presets(base_prefix, preserve_selection=True)
            self._on_preset_changed(self.cmb_preset.currentIndex())

            QMessageBox.information(
                self, "Success",
                f"Body preset saved (.gr2 + .json):\n{out_path}\n{json_out_path}\n"
                f"(Source mesh: {os.path.basename(body_path)}, {len(body_all)} verts)"
            )
            return True
        except Exception as e:
            show_copyable_error(self, "Save Preset Error", e)
            return False


# ==============================================================================
# ==================== ЧАСТЬ 42: ОБНОВЛЕНИЕ ВЬЮПОРТА И ОБЩИЙ СБРОС ============
# ==============================================================================
    def update_mesh(self):
        """Recalculates vertex coordinates, updates the 3D viewport (without LOD overlap), and updates the reference body."""
        if self.morphed_pv_mesh is None:
            return

        current_all = self._compute_current_all_vertices()
        self.morphed_pv_mesh.points = self._extract_primary_vertices(current_all)
        apply_smooth_normals(self.morphed_pv_mesh, self.seam_groups)

        if self.ref_body_pv_mesh is not None and self.ref_body_verts is not None:
            deformed_body = self.ref_body_verts.copy()
            for m in self.morphs:
                val = m['spinbox'].value()
                if val != 0 and m.get('body_delta') is not None:
                    deformed_body += m['body_delta'] * (val / 100.0)
            self.ref_body_pv_mesh.points = deformed_body
            apply_smooth_normals(self.ref_body_pv_mesh, self.ref_body_seam_groups)

        if self._hovered_morph is not None:
            self._apply_hover_highlight(self._hovered_morph, self._hovered_axis_info)
        else:
            self.plotter_morphed.render()

    def reset_sliders(self):
        """Prompts for confirmation and resets all sliders, shifts, scales, preset weights, drawers, and camera."""
        reply = QMessageBox.question(
            self, "Confirm Reset",
            "Reset all morphs, shifts, scales, and return the camera to its default position?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        for m in self.morphs:
            m['offset'] = np.zeros(3, dtype=np.float64)
            m['scale'] = np.ones(3, dtype=np.float64)
            m['preset_weight'] = 0.0
            self._update_morph_transform_label(m)
            if m.get('drawer_btn') is not None:
                m['drawer_btn'].setChecked(False)

            m['slider'].blockSignals(True)
            m['slider'].setValue(0)
            m['slider'].blockSignals(False)

            m['spinbox'].blockSignals(True)
            m['spinbox'].setValue(0)
            m['spinbox'].blockSignals(False)

        self.update_mesh()
        self.reset_camera_view()


# ==============================================================================
# ==================== ЧАСТЬ 43: ОДИНОЧНЫЙ ЭКСПОРТ МОДЕЛЕЙ ====================
# ==============================================================================
    def _export_single_outfit_file(self, in_path, output_dir, morphed_all, orig_all=None):
        """
        Exports morphed geometry to .gr2 by directly patching vertex positions in the original .gr2
        via LSLib.dll (preserving Cloth Physics & Body Masks), with Divine.exe fallback.
        """
        if not find_divine_exe() and not find_lslib_dll():
            raise FileNotFoundError(
                "LSLib is not installed.\n"
                "Please click 'Install LSLib (.gr2)' at the top of the panel to export .gr2 files."
            )

        stem = os.path.splitext(os.path.basename(in_path))[0]
        gr2_out = os.path.join(output_dir, f"{stem}.gr2")
        src_dae = resolve_to_dae_path(in_path)

        if orig_all is None:
            _, _, orig_all, _ = parse_dae_data(src_dae)

        if in_path.lower().endswith(".gr2") and os.path.exists(in_path):
            if patch_gr2_vertices_direct(in_path, gr2_out, orig_all, morphed_all):
                return [gr2_out]

        conform_src = in_path if in_path.lower().endswith(".gr2") else None
        dae_tmp = os.path.join(output_dir, f"{stem}.dae")
        save_modified_dae(src_dae, dae_tmp, morphed_all)
        try:
            run_divine_convert(dae_tmp, gr2_out, conform_gr2=conform_src)
        finally:
            if os.path.exists(dae_tmp):
                try:
                    os.remove(dae_tmp)
                except OSError:
                    pass

        return [gr2_out]

    def _get_outfit_data_rel_dir(self, outfit_path):
        """
        If outfit_path is inside Base_Outfit/Data/..., returns the relative path starting with 'Data/...'
        for its parent directory. Otherwise returns None.
        """
        outfits_dir = os.path.abspath(os.path.join(get_app_dir(), "Base_Outfit"))
        abs_outfit = os.path.abspath(outfit_path)
        try:
            rel_file = os.path.relpath(abs_outfit, outfits_dir)
        except ValueError:
            return None

        if rel_file.startswith(".."):
            return None

        parts = rel_file.split(os.sep)
        if len(parts) >= 2 and parts[0].lower() == "data":
            return os.path.join("Data", *parts[1:-1])
        return None

    def _ask_non_data_outfit_destination(self, is_batch=False):
        """
        Prompts the user when an outfit is outside Base_Outfit/Data.
        Returns ('custom', dir), ('morphed', dir), ('skip', None), or ('cancel', None).
        """
        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Warning)
        msg_box.setWindowTitle("Non-Base Game Outfit")
        if is_batch:
            msg_box.setText(
                "Some matching outfits are located outside 'Base_Outfit\\Data'.\n"
                "They do not appear to be base game files.\n\n"
                "Where would you like to save those outfits?"
            )
        else:
            msg_box.setText(
                "This outfit does not appear to be a base game file (it is outside 'Base_Outfit\\Data').\n\n"
                "Would you like to choose a custom save folder or send it to 'Morphed_Outfit'?"
            )

        btn_choose = msg_box.addButton("Choose Folder...", QMessageBox.AcceptRole)
        btn_morphed = msg_box.addButton("Send to Morphed_Outfit", QMessageBox.ActionRole)
        btn_skip = msg_box.addButton("Skip Non-Base", QMessageBox.DestructiveRole) if is_batch else None
        btn_cancel = msg_box.addButton("Cancel All" if is_batch else "Cancel", QMessageBox.RejectRole)
        msg_box.setDefaultButton(btn_morphed)
        msg_box.exec_()

        clicked = msg_box.clickedButton()
        if clicked == btn_choose:
            chosen_dir = QFileDialog.getExistingDirectory(self, "Select Destination Folder", get_app_dir())
            if chosen_dir:
                return "custom", chosen_dir
            return "cancel", None
        if clicked == btn_morphed:
            return "morphed", os.path.join(get_app_dir(), "Morphed_Outfit")
        if btn_skip is not None and clicked == btn_skip:
            return "skip", None
        return "cancel", None

    def save_result(self):
        """Saves the morphed mesh as .gr2 (preserving Cloth Physics & Body Masks) to Morphed_Outfit."""
        if self.morphed_pv_mesh is None or not self.base_file:
            return

        if not self._ensure_preset_saved_before_export():
            return

        script_dir = get_app_dir()
        output_dir = os.path.join(script_dir, "Morphed_Outfit")
        os.makedirs(output_dir, exist_ok=True)

        stem = os.path.splitext(os.path.basename(self.base_file))[0]
        target_check = os.path.join(output_dir, f"{stem}.gr2")

        if os.path.exists(target_check):
            reply = QMessageBox.question(
                self, "Confirm Overwrite",
                f"File '{os.path.basename(target_check)}' already exists in Morphed_Outfit.\nOverwrite it?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                return

        try:
            current_all = self._compute_current_all_vertices()
            saved_files = self._export_single_outfit_file(
                self.base_file, output_dir, current_all, orig_all=self.all_base_vertices
            )
            QMessageBox.information(self, "Success", "Model saved:\n" + "\n".join(saved_files))
        except Exception as e:
            show_copyable_error(self, "Save Error", e)

    def save_result_to_game(self):
        """Exports the active outfit as .gr2 directly into the BG3 Data folder preserving its subfolder hierarchy."""
        if self.morphed_pv_mesh is None or not self.base_file:
            return

        if not self._ensure_preset_saved_before_export():
            return

        data_rel_dir = self._get_outfit_data_rel_dir(self.base_file)
        if data_rel_dir is not None:
            game_dir = resolve_bg3_game_dir(self)
            if not game_dir:
                return
            output_dir = os.path.join(game_dir, data_rel_dir)
        else:
            mode, chosen_dir = self._ask_non_data_outfit_destination(is_batch=False)
            if mode == "cancel" or not chosen_dir:
                return
            output_dir = chosen_dir

        os.makedirs(output_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(self.base_file))[0]
        target_check = os.path.join(output_dir, f"{stem}.gr2")

        if os.path.exists(target_check):
            reply = QMessageBox.question(
                self, "Confirm Overwrite",
                f"File '{os.path.basename(target_check)}' already exists in:\n{output_dir}\n\nOverwrite it?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                return

        try:
            current_all = self._compute_current_all_vertices()
            saved_files = self._export_single_outfit_file(
                self.base_file, output_dir, current_all, orig_all=self.all_base_vertices
            )
            QMessageBox.information(self, "Success", "Model saved to game:\n" + "\n".join(saved_files))
        except Exception as e:
            show_copyable_error(self, "Save to Game Error", e)


# ==============================================================================
# ==================== ЧАСТЬ 44: ПАКЕТНЫЙ ЭКСПОРТ (СБОР И ОДИНОЧНОЕ ТЕЛО) ======
# ==============================================================================
    def _get_batch_worker_count(self):
        """Returns adaptive thread count (1 on single-core, up to 6 on multi-core CPUs)."""
        return max(1, min(6, os.cpu_count() or 1))

    def _collect_matching_outfit_paths(self):
        """Recursively collects all .dae / .gr2 files in Base_Outfit for the active body or its master-body group."""
        outfits_dir = os.path.join(get_app_dir(), "Base_Outfit")
        if not os.path.isdir(outfits_dir):
            return None

        ref_name = os.path.splitext(os.path.basename(self.ref_body_file))[0]
        prefixes = _get_outfit_prefixes_for_body(ref_name)
        outfit_paths = []
        for root, _, files in os.walk(outfits_dir):
            for f in files:
                if f.lower().endswith((".dae", ".gr2")) and f.upper().startswith(prefixes):
                    outfit_paths.append(os.path.join(root, f))
        outfit_paths.sort(key=lambda p: os.path.basename(p).lower())
        return outfit_paths

    def _estimate_batch_conversion_stats(self, file_paths):
        """Estimates uncached .gr2 count and approximate parallel processing duration."""
        has_direct_patcher = bool(find_lslib_dll() and ensure_gr2_patcher_built())
        workers = self._get_batch_worker_count()
        speedup = 1.0 if workers <= 1 else (workers * 0.72)

        uncached_gr2 = 0
        total_sec = 0.0

        for p in file_paths:
            abs_src = os.path.abspath(p)
            if p.lower().endswith(".gr2"):
                cached_dae = _get_short_cached_dae_path(abs_src)
                is_cached = os.path.exists(cached_dae) and (os.path.getmtime(cached_dae) >= os.path.getmtime(abs_src))
                if is_cached:
                    total_sec += 0.25 if has_direct_patcher else 0.65
                else:
                    uncached_gr2 += 1
                    total_sec += 0.95 if has_direct_patcher else 1.35
            else:
                total_sec += 0.55

        sec_int = max(1, int(round((total_sec * 2.0) / speedup)))

        if sec_int < 60:
            time_str = f"~{sec_int} sec"
        else:
            mins = sec_int // 60
            secs = sec_int % 60
            time_str = f"~{mins} min {secs} sec" if secs > 0 else f"~{mins} min"

        return uncached_gr2, time_str

    def save_all_available_outfits(self):
        """Batch-morphs all matching outfits from Base_Outfit (recursively) into Morphed_Outfit as .gr2."""
        if not self.ref_body_file or self.ref_body_verts is None:
            QMessageBox.warning(self, "Warning", "Please select a body-type first!")
            return

        if not self._ensure_preset_saved_before_export():
            return

        outfit_paths = self._collect_matching_outfit_paths()
        if outfit_paths is None:
            QMessageBox.warning(self, "Warning", "Folder 'Base_Outfit' not found!")
            return

        ref_name = os.path.splitext(os.path.basename(self.ref_body_file))[0]
        if not outfit_paths:
            prefixes_str = ", ".join(_get_outfit_prefixes_for_body(ref_name))
            QMessageBox.information(self, "No Outfits", f"No matching outfits found in Base_Outfit for '{prefixes_str}'.")
            return

        uncached_cnt, est_time = self._estimate_batch_conversion_stats(outfit_paths)
        workers = self._get_batch_worker_count()
        reply = QMessageBox.question(
            self,
            "Confirm Batch Morphing (Direct .gr2 Patch)",
            f"A batch of {len(outfit_paths)} outfits for '{ref_name}' is ready to be morphed "
            f"with direct .gr2 vertex patching ({uncached_cnt} files require initial geometry unpacking).\n\n"
            f"• Destination: Morphed_Outfit\n"
            f"• Parallel worker threads: {workers}\n"
            f"• Estimated completion time: {est_time}\n\n"
            f"Warning: Any existing .gr2 files with the same names in Morphed_Outfit will be overwritten!\n\n"
            f"Do you want to start batch processing now?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        output_dir = os.path.join(get_app_dir(), "Morphed_Outfit")
        os.makedirs(output_dir, exist_ok=True)
        self._run_batch_outfit_export([(p, output_dir) for p in outfit_paths])

    def save_all_available_outfits_to_game(self):
        """Batch-morphs all matching outfits into the BG3 Data folder preserving subfolder structures."""
        if not self.ref_body_file or self.ref_body_verts is None:
            QMessageBox.warning(self, "Warning", "Please select a body-type first!")
            return

        if not self._ensure_preset_saved_before_export():
            return

        outfit_paths = self._collect_matching_outfit_paths()
        if outfit_paths is None:
            QMessageBox.warning(self, "Warning", "Folder 'Base_Outfit' not found!")
            return

        ref_name = os.path.splitext(os.path.basename(self.ref_body_file))[0]
        if not outfit_paths:
            prefixes_str = ", ".join(_get_outfit_prefixes_for_body(ref_name))
            QMessageBox.information(self, "No Outfits", f"No matching outfits found in Base_Outfit for '{prefixes_str}'.")
            return

        data_items = []
        non_data_items = []
        for p in outfit_paths:
            rel_d = self._get_outfit_data_rel_dir(p)
            if rel_d is not None:
                data_items.append((p, rel_d))
            else:
                non_data_items.append(p)

        game_dir = None
        if data_items:
            game_dir = resolve_bg3_game_dir(self)
            if not game_dir:
                return

        non_data_target_dir = None
        if non_data_items:
            mode, non_data_target_dir = self._ask_non_data_outfit_destination(is_batch=True)
            if mode == "cancel":
                return

        export_plan = []
        for p, rel_d in data_items:
            export_plan.append((p, os.path.join(game_dir, rel_d)))
        if non_data_target_dir:
            for p in non_data_items:
                export_plan.append((p, non_data_target_dir))

        if not export_plan:
            return

        planned_sources = [p for p, _ in export_plan]
        uncached_cnt, est_time = self._estimate_batch_conversion_stats(planned_sources)
        workers = self._get_batch_worker_count()

        reply = QMessageBox.question(
            self,
            "Confirm Batch Export to Game (Direct .gr2 Patch)",
            f"A batch of {len(export_plan)} outfits for '{ref_name}' is ready to be exported "
            f"with direct .gr2 vertex patching ({uncached_cnt} files require initial geometry unpacking).\n\n"
            f"• Base game outfits (to Data\\...): {len(data_items)}\n"
            f"• Non-base outfits: {len(non_data_items) if non_data_target_dir else 0}\n"
            f"• Parallel worker threads: {workers}\n"
            f"• Estimated completion time: {est_time}\n\n"
            f"Warning: Existing .gr2 files at the destination paths will be overwritten!\n\n"
            f"Do you want to start batch export now?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        self._run_batch_outfit_export(export_plan)

    def _run_batch_outfit_export(self, export_plan):
        """Runs batch morphing asynchronously in a background QThread without double-applying preset deltas."""
        bind_source_verts = self.orig_body_verts if self.orig_body_verts is not None else self.ref_body_verts
        morph_snapshots = [
            {
                'val': int(m['spinbox'].value()),
                'preset_weight': float(m.get('preset_weight', 0.0)),
                'scale': m['scale'].copy(),
                'offset': m['offset'].copy(),
                'body_delta': m.get('body_delta').copy() if m.get('body_delta') is not None else None,
                'delta': None,
            }
            for m in self.morphs
        ]

        dlg = BatchMorphProgressDialog(len(export_plan), self)
        worker = BatchMorphWorker(
            export_plan=export_plan,
            bind_source_verts=bind_source_verts,
            preset_body_delta=self.preset_body_delta,
            morph_snapshots=morph_snapshots,
            parent=dlg
        )

        dlg.cancel_requested.connect(worker.request_cancel)
        worker.item_processed.connect(dlg.append_result)
        worker.batch_finished.connect(dlg.finish)
        worker.finished.connect(worker.deleteLater)

        worker.start()
        dlg.exec_()


# ==============================================================================
# ==================== ЧАСТЬ 45: ПОДГОТОВКА СНИМКОВ ПРЕСЕТОВ ДЛЯ МУЛЬТИ-ЭКСПОРТА
# ==============================================================================
    def _collect_all_base_bodies_and_presets(self):
        """Returns list of tuples (body_stem, body_path, [(preset_display, preset_path), ...])."""
        app_dir = get_app_dir()
        base_bodies_dir = os.path.join(app_dir, "Base_Bodies")
        presets_dir = os.path.join(app_dir, "Morph_Presets")
        if not os.path.isdir(base_bodies_dir):
            return []

        result = []
        for fname in sorted(os.listdir(base_bodies_dir)):
            if not (fname.lower().endswith((".dae", ".gr2")) and "NKD_BODY" in fname.upper()):
                continue
            body_path = os.path.join(base_bodies_dir, fname)
            body_stem = os.path.splitext(fname)[0]
            expected_prefix = f"{body_stem}_PRESET_".upper()

            presets = []
            if os.path.isdir(presets_dir):
                for p_fname in sorted(os.listdir(presets_dir)):
                    if not p_fname.lower().endswith((".dae", ".gr2")):
                        continue
                    p_stem = os.path.splitext(p_fname)[0]
                    if p_stem.upper().startswith(expected_prefix):
                        short_name = p_stem[len(expected_prefix):] or p_stem
                        presets.append((short_name, os.path.join(presets_dir, p_fname)))

            result.append((body_stem, body_path, presets))
        return result

    def _build_morph_snapshots_for_preset(self, base_body_path, preset_path):
        """Builds bind_source_verts, preset_body_delta, and morph_snapshots without double-applying baked preset morphs."""
        orig_render, _, orig_all, orig_ranges = parse_dae_data(resolve_to_dae_path(base_body_path))
        preset_render, _, _, _ = parse_dae_data(resolve_to_dae_path(preset_path))

        preset_body_delta = None
        if len(orig_render) == len(preset_render):
            preset_body_delta = preset_render - orig_render
            preset_body_delta[np.abs(preset_body_delta) < 1e-5] = 0.0

        morph_snapshots = []
        json_path = os.path.splitext(preset_path)[0] + ".json"
        if os.path.exists(json_path):
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            morph_settings = data.get("morph_corrections", {})
            morph_dir = os.path.join(get_app_dir(), "Morph_Sliders")

            base_render_uvs = None
            try:
                _, _, _, _, base_render_uvs, _ = parse_dae_data(resolve_to_dae_path(base_body_path), return_uvs=True)
            except Exception:
                pass

            for morph_name, cfg in morph_settings.items():
                if not isinstance(cfg, dict):
                    continue
                offset = np.array(cfg.get("offset", [0.0, 0.0, 0.0]), dtype=np.float64)
                scale = np.array(cfg.get("scale", [1.0, 1.0, 1.0]), dtype=np.float64)
                preset_weight = float(cfg.get("weight", cfg.get("value", 0.0) / 100.0))

                has_corr = (abs(preset_weight) > 0.0) and (np.any(scale != 1.0) or np.any(offset != 0.0))
                if abs(preset_weight) < 1e-6 and not has_corr:
                    continue

                cand_gr2 = os.path.join(morph_dir, f"{morph_name}.gr2")
                if not os.path.exists(cand_gr2):
                    continue

                t_render, _, t_all, t_ranges, t_uvs, _ = parse_dae_data(resolve_to_dae_path(cand_gr2), return_uvs=True)
                aligned_all = self._align_morph_to_base_submeshes(orig_all, orig_ranges, t_all, t_ranges)
                if aligned_all is not None:
                    b_all_delta = aligned_all - orig_all
                    chunks = [b_all_delta[s:e] for s, e, is_prim in orig_ranges if is_prim]
                    b_delta = np.vstack(chunks) if chunks else b_all_delta[:len(orig_render)]
                else:
                    b_delta = self._compute_safe_primary_delta(orig_render, t_render, base_render_uvs, t_uvs)

                b_delta[np.abs(b_delta) < 1e-4] = 0.0
                morph_snapshots.append({
                    'val': 0,
                    'preset_weight': preset_weight,
                    'scale': scale,
                    'offset': offset,
                    'body_delta': b_delta,
                    'delta': None,
                })

        return orig_render, preset_body_delta, morph_snapshots


# ==============================================================================
# ==================== ЧАСТЬ 46: МУЛЬТИ-ЭКСПОРТ ДЛЯ ВСЕХ ТЕЛ В ИГРУ ============
# ==============================================================================
    def save_all_body_types_outfits_to_game(self):
        """Prompts user to choose a preset per body type and batch-exports all matching outfits to game folders."""
        bodies_info = self._collect_all_base_bodies_and_presets()
        if not bodies_info:
            QMessageBox.warning(self, "Warning", "No reference bodies found in 'Base_Bodies'!")
            return

        outfits_dir = os.path.join(get_app_dir(), "Base_Outfit")
        if not os.path.isdir(outfits_dir):
            QMessageBox.warning(self, "Warning", "Folder 'Base_Outfit' not found!")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Batch Export for All Body Types to Game Folders")
        dlg.resize(620, 440)
        dlg.setModal(True)

        v_lay = QVBoxLayout(dlg)
        lbl_desc = QLabel(
            "Select a preset for each body type you wish to batch-morph into your Baldur's Gate 3 Data folders.\n"
            "• Body types set to 'Skip (Do not morph)' or without available presets will be skipped.\n"
            "• Master bodies (Large_M_, Large_F_, Common_M_, Common_F_) automatically morph all outfits in their shared race group.\n"
            "• Warning: Existing .gr2 files at the destination game folders will be overwritten!"
        )
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("background-color: #f4f6f8; border: 1px solid #d0d7de; padding: 8px; font-size: 11px;")
        v_lay.addWidget(lbl_desc)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        list_w = QWidget()
        grid = QGridLayout(list_w)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        combos = []
        for row_idx, (body_stem, body_path, presets) in enumerate(bodies_info):
            lbl_b = QLabel(f"<b>{body_stem}</b>")
            cmb = QComboBox()
            if not presets:
                cmb.addItem("No presets available (Skip)", "")
                cmb.setEnabled(False)
            else:
                cmb.addItem("Skip (Do not morph)", "")
                for p_disp, p_path in presets:
                    cmb.addItem(p_disp, p_path)
            grid.addWidget(lbl_b, row_idx, 0)
            grid.addWidget(cmb, row_idx, 1)
            combos.append((body_stem, body_path, cmb))

        scroll.setWidget(list_w)
        v_lay.addWidget(scroll, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.setMinimumHeight(32)
        btn_cancel.clicked.connect(dlg.reject)

        btn_start = QPushButton("Start Multi-Body Export")
        btn_start.setMinimumHeight(32)
        btn_start.setStyleSheet("font-weight: bold; background-color: #1e5631; color: white; padding: 0px 14px;")
        btn_start.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_start)
        v_lay.addLayout(btn_row)

        if dlg.exec_() != QDialog.Accepted:
            return

        selected_tasks = []
        for body_stem, body_path, cmb in combos:
            p_path = cmb.currentData()
            if p_path and os.path.exists(p_path):
                selected_tasks.append((body_stem, body_path, p_path))

        if not selected_tasks:
            QMessageBox.information(self, "Nothing Selected", "No presets were selected. Batch export cancelled.")
            return

        game_dir = resolve_bg3_game_dir(self)
        if not game_dir:
            return

        all_sources = []
        task_plans = []
        non_data_count = 0

        for body_stem, body_path, p_path in selected_tasks:
            prefixes = _get_outfit_prefixes_for_body(body_stem)
            matched_files = []
            for root, _, files in os.walk(outfits_dir):
                for f in files:
                    if f.lower().endswith((".dae", ".gr2")) and f.upper().startswith(prefixes):
                        matched_files.append(os.path.join(root, f))
            matched_files.sort(key=lambda p: os.path.basename(p).lower())

            plan_for_body = []
            for fp in matched_files:
                rel_d = self._get_outfit_data_rel_dir(fp)
                if rel_d is not None:
                    plan_for_body.append((fp, os.path.join(game_dir, rel_d)))
                    all_sources.append(fp)
                else:
                    non_data_count += 1
            if plan_for_body:
                task_plans.append((body_stem, body_path, p_path, plan_for_body))

        if not all_sources:
            QMessageBox.information(
                self, "No Matching Outfits",
                "No outfits inside 'Base_Outfit\\Data\\...' matched the selected body types."
            )
            return

        uncached_cnt, est_time = self._estimate_batch_conversion_stats(all_sources)
        workers = self._get_batch_worker_count()
        extra_note = f"\n• Skipped non-Data outfits: {non_data_count}" if non_data_count > 0 else ""

        confirm = QMessageBox.question(
            self,
            "Confirm Multi-Body Export to Game Folders",
            f"Ready to morph {len(all_sources)} outfits across {len(task_plans)} body type(s) "
            f"into your Baldur's Gate 3 Data folders ({uncached_cnt} files require initial geometry unpacking).{extra_note}\n\n"
            f"• Parallel worker threads: {workers}\n"
            f"• Estimated completion time: {est_time}\n\n"
            f"Warning: Existing .gr2 files in your game folders will be overwritten!\n\n"
            f"Do you want to proceed?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if confirm != QMessageBox.Yes:
            return

        built_jobs = []
        try:
            for body_stem, body_path, p_path, plan_for_body in task_plans:
                b_verts, p_delta, m_snaps = self._build_morph_snapshots_for_preset(body_path, p_path)
                built_jobs.append({
                    'body_stem': body_stem,
                    'export_plan': plan_for_body,
                    'bind_source_verts': b_verts,
                    'preset_body_delta': p_delta,
                    'morph_snapshots': m_snaps,
                })
        except Exception as e:
            show_copyable_error(self, "Preset Preparation Error", e)
            return

        prog_dlg = BatchMorphProgressDialog(len(all_sources), self)
        worker = MultiBodyBatchWorker(built_jobs, parent=prog_dlg)
        prog_dlg.cancel_requested.connect(worker.request_cancel)
        worker.item_processed.connect(prog_dlg.append_result)
        worker.batch_finished.connect(prog_dlg.finish)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        prog_dlg.exec_()


# ==============================================================================
# ==================== ЧАСТЬ 47: ОЧИСТКА ПАПОК ИГРЫ ============================
# ==============================================================================
    def clean_game_folders(self):
        """Scans game Data folders matching Base_Outfit\\Data subfolders and deletes selected body-type morphs."""
        game_dir = resolve_bg3_game_dir(self)
        if not game_dir:
            return

        base_data_dir = os.path.join(get_app_dir(), "Base_Outfit", "Data")
        if not os.path.isdir(base_data_dir):
            QMessageBox.warning(
                self, "Folder Not Found",
                "Subfolder 'Base_Outfit\\Data' does not exist.\n"
                "Cannot determine which game folders to scan."
            )
            return

        rel_subdirs = set()
        for root, _, files in os.walk(base_data_dir):
            if any(f.lower().endswith((".gr2", ".dae")) for f in files) or root != base_data_dir:
                rel_d = os.path.relpath(root, base_data_dir)
                rel_subdirs.add(rel_d)

        files_by_prefix = {}
        for rel_d in sorted(rel_subdirs):
            game_sub = os.path.join(game_dir, "Data") if rel_d == "." else os.path.join(game_dir, "Data", rel_d)
            if not os.path.isdir(game_sub):
                continue
            for fname in os.listdir(game_sub):
                if not fname.lower().endswith(".gr2"):
                    continue
                full_fp = os.path.join(game_sub, fname)
                if not os.path.isfile(full_fp):
                    continue
                pref = _extract_race_gender_prefix(fname)
                files_by_prefix.setdefault(pref, []).append(full_fp)

        if not files_by_prefix:
            QMessageBox.information(
                self, "Clean Game Folders",
                "No morphed .gr2 files were found in the corresponding game Data folders."
            )
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Clean Game Folders (Revert to Native Models)")
        dlg.resize(560, 420)
        dlg.setModal(True)

        v_lay = QVBoxLayout(dlg)
        lbl_info = QLabel(
            "This tool scans your Baldur's Gate 3 'Data' subfolders matching 'Base_Outfit\\Data\\...' "
            "and removes previously exported morphed .gr2 files.\n\n"
            "• After deleting these files, the game will automatically revert to its original native models.\n"
            "• Select the body types whose morphed outfit files you want to remove:"
        )
        lbl_info.setWordWrap(True)
        lbl_info.setStyleSheet("background-color: #fdf2e9; border: 1px solid #e6b0aa; padding: 8px; font-size: 11px;")
        v_lay.addWidget(lbl_info)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        list_w = QWidget()
        list_lay = QVBoxLayout(list_w)
        list_lay.setAlignment(Qt.AlignTop)

        checkboxes = []
        for pref in sorted(files_by_prefix.keys()):
            flist = files_by_prefix[pref]
            cb = QCheckBox(f"{pref}   ({len(flist)} .gr2 file(s) found in game Data folders)")
            cb.setChecked(True)
            cb.setStyleSheet("font-weight: bold; font-size: 11px; padding: 3px;")
            list_lay.addWidget(cb)
            checkboxes.append((pref, flist, cb))

        scroll.setWidget(list_w)
        v_lay.addWidget(scroll, stretch=1)

        sel_row = QHBoxLayout()
        btn_sel_all = QPushButton("Select All")
        btn_sel_none = QPushButton("Unselect All")
        btn_sel_all.clicked.connect(lambda: [cb.setChecked(True) for _, _, cb in checkboxes])
        btn_sel_none.clicked.connect(lambda: [cb.setChecked(False) for _, _, cb in checkboxes])
        sel_row.addWidget(btn_sel_all)
        sel_row.addWidget(btn_sel_none)
        sel_row.addStretch(1)
        v_lay.addLayout(sel_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.setMinimumHeight(32)
        btn_cancel.clicked.connect(dlg.reject)

        btn_delete = QPushButton("Delete Selected Morphs")
        btn_delete.setMinimumHeight(32)
        btn_delete.setStyleSheet("font-weight: bold; background-color: #b03a2e; color: white; padding: 0px 14px;")
        btn_delete.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_delete)
        v_lay.addLayout(btn_row)

        if dlg.exec_() != QDialog.Accepted:
            return

        to_delete = []
        chosen_prefs = []
        for pref, flist, cb in checkboxes:
            if cb.isChecked():
                chosen_prefs.append(pref)
                to_delete.extend(flist)

        if not to_delete:
            QMessageBox.information(self, "Nothing Selected", "No body types were selected for cleanup.")
            return

        confirm = QMessageBox.question(
            self,
            "Confirm Deletion from Game Folders",
            f"Are you sure you want to permanently delete {len(to_delete)} .gr2 file(s) "
            f"for body type(s): {', '.join(chosen_prefs)}?\n\n"
            f"The game will use native models for these outfits after deletion.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if confirm != QMessageBox.Yes:
            return

        deleted_cnt = 0
        errors = []
        for fp in to_delete:
            try:
                if os.path.exists(fp):
                    os.remove(fp)
                    deleted_cnt += 1
            except Exception as ex:
                errors.append(f"{os.path.basename(fp)}: {ex}")

        if errors:
            show_copyable_error(
                self, "Cleanup Completed with Errors",
                f"Deleted {deleted_cnt} file(s), but failed on {len(errors)}:\n\n" + "\n".join(errors)
            )
        else:
            QMessageBox.information(
                self, "Cleanup Complete",
                f"Successfully removed {deleted_cnt} morphed .gr2 file(s) from your game folders.\n"
                f"Affected outfits are now back to native game models."
            )

# ==============================================================================
# ==================== ЧАСТЬ 48: ФОНОВЫЙ ПОТОК — РАСЧЁТ ВЕРШИН ================
# ==============================================================================
from concurrent.futures import ThreadPoolExecutor, as_completed


class BatchMorphWorker(QThread):
    """Adaptive multi-threaded worker for non-blocking batch outfit morphing with skeleton-proxy skip."""
    item_processed = pyqtSignal(int, int, str, str)
    batch_finished = pyqtSignal(int, int, int, bool)

    def __init__(self, export_plan, bind_source_verts, preset_body_delta, morph_snapshots, parent=None):
        super().__init__(parent)
        self.export_plan = export_plan
        self.bind_source_verts = bind_source_verts.copy()
        self.preset_body_delta = preset_body_delta.copy() if preset_body_delta is not None else None
        self.morph_snapshots = morph_snapshots
        self._cancel_event = threading.Event()

    def request_cancel(self):
        self._cancel_event.set()

    def _stitch_by_ranges(self, outfit_all_verts, deltas, geom_ranges, tol=1e-6):
        if deltas is None or len(outfit_all_verts) == 0:
            return deltas
        ranges = geom_ranges if geom_ranges else [(0, len(outfit_all_verts), True)]
        out = deltas.copy()
        for start, end, _ in ranges:
            v_chunk = outfit_all_verts[start:end]
            if len(v_chunk) == 0:
                continue
            groups = build_seam_groups(v_chunk, tol=tol)
            if not groups:
                continue
            d_chunk = out[start:end]
            for grp in groups:
                d_chunk[grp] = np.mean(d_chunk[grp], axis=0)
            out[start:end] = d_chunk
        return out

    def _morph_vertices(self, outfit_all_verts, shared_kdtree, geom_ranges=None):
        k = min(8, len(self.bind_source_verts))
        dists, bind_idx = shared_kdtree.query(outfit_all_verts, k=k)
        if k == 1:
            dists = dists[:, np.newaxis]
            bind_idx = bind_idx[:, np.newaxis]

        bind_w = 1.0 / (dists ** 2 + 1e-4)
        bind_w /= np.sum(bind_w, axis=1, keepdims=True)

        min_dist = dists[:, 0]
        falloff = np.ones(len(outfit_all_verts), dtype=np.float64)
        far_mask = min_dist > 0.14
        if np.any(far_mask):
            falloff[far_mask] = 0.45 + 0.55 * np.exp(-((min_dist[far_mask] - 0.14) / 0.12) ** 2)
        bind_w *= falloff[:, np.newaxis]

        new_all = outfit_all_verts.copy()
        has_preset = self.preset_body_delta is not None and len(self.preset_body_delta) == len(self.bind_source_verts)
        if has_preset:
            raw_preset = np.einsum('ij,ijk->ik', bind_w, self.preset_body_delta[bind_idx])
            raw_preset = smooth_outfit_deltas(outfit_all_verts, raw_preset)
            new_all += self._stitch_by_ranges(outfit_all_verts, raw_preset, geom_ranges)

        for m in self.morph_snapshots:
            val = m['val']
            effective_weight = (val / 100.0) + float(m.get('preset_weight', 0.0))
            corr_weight = abs(effective_weight)

            has_scale = bool(np.any(m['scale'] != 1.0))
            has_offset = bool(np.any(m['offset'] != 0.0))
            has_corr = (corr_weight > 0.0) and (has_scale or has_offset)

            if val == 0 and not has_corr:
                continue

            body_delta = m['body_delta']
            if body_delta is not None and len(body_delta) == len(self.bind_source_verts):
                outfit_delta = np.einsum('ij,ijk->ik', bind_w, body_delta[bind_idx])
                outfit_delta = smooth_outfit_deltas(outfit_all_verts, outfit_delta)
            elif m['delta'] is not None and len(m['delta']) == len(outfit_all_verts):
                outfit_delta = m['delta'].copy()
            else:
                continue

            outfit_delta[np.abs(outfit_delta) < 1e-4] = 0.0
            outfit_delta = self._stitch_by_ranges(outfit_all_verts, outfit_delta, geom_ranges)

            if val != 0:
                new_all += outfit_delta * (val / 100.0)

            if has_corr:
                mag = np.linalg.norm(outfit_delta, axis=1)
                max_mag = np.max(mag)
                if max_mag > 1e-6:
                    influence = mag / max_mag
                    pivot = np.average(outfit_all_verts, axis=0, weights=influence)
                else:
                    influence = np.zeros_like(mag)
                    pivot = np.mean(outfit_all_verts, axis=0)

                if has_scale:
                    rel_pos = outfit_all_verts - pivot
                    scale_delta = rel_pos * (m['scale'] - 1.0)
                    new_all += (influence[:, np.newaxis] * scale_delta) * corr_weight

                if has_offset:
                    new_all += (influence[:, np.newaxis] * m['offset']) * corr_weight

        return new_all

# ==============================================================================
# ==================== ЧАСТЬ 49: ФОНОВЫЙ ПОТОК — ЭКСПОРТ ФАЙЛОВ ================
# ==============================================================================
    def _process_single_item(self, in_path, dest_dir, shared_kdtree, divine_exe, has_lslib):
        if self._cancel_event.is_set():
            return None, None

        fname = os.path.basename(in_path)
        if not has_lslib:
            raise FileNotFoundError(
                "LSLib is not installed.\n"
                "Please click 'Install LSLib (.gr2)' at the top of the panel to export .gr2 files."
            )

        os.makedirs(dest_dir, exist_ok=True)
        with temporary_dae_from_model(in_path) as dae_in:
            try:
                _, _, outfit_all_verts, geom_ranges = parse_dae_data(dae_in)
            except NoPolygonMeshError:
                return "skip", f"{fname} (no polygon mesh / skeleton proxy)"

            morphed_all = self._morph_vertices(outfit_all_verts, shared_kdtree, geom_ranges=geom_ranges)

            stem = os.path.splitext(fname)[0]
            gr2_out = os.path.join(dest_dir, f"{stem}.gr2")

            patched = False
            if in_path.lower().endswith(".gr2") and os.path.exists(in_path):
                patched = patch_gr2_vertices_direct(in_path, gr2_out, outfit_all_verts, morphed_all)

            if not patched:
                conform_src = in_path if in_path.lower().endswith(".gr2") else None
                tmp_fd, dae_tmp = tempfile.mkstemp(suffix=".dae", prefix=f"{stem}_")
                os.close(tmp_fd)
                save_modified_dae(dae_in, dae_tmp, morphed_all)
                try:
                    run_divine_convert(dae_tmp, gr2_out, divine_exe=divine_exe, conform_gr2=conform_src)
                finally:
                    if os.path.exists(dae_tmp):
                        try:
                            os.remove(dae_tmp)
                        except OSError:
                            pass

        return "ok", f"{os.path.basename(gr2_out)} -> {dest_dir}"

    def run(self):
        shared_kdtree = cKDTree(self.bind_source_verts)
        divine_exe = find_divine_exe()
        has_lslib = bool(divine_exe or find_lslib_dll())
        ensure_gr2_patcher_built()

        total = len(self.export_plan)
        ok_count = 0
        skip_count = 0
        err_count = 0
        done_count = 0
        max_workers = max(1, min(6, os.cpu_count() or 1))

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_path = {
                executor.submit(
                    self._process_single_item, in_path, dest_dir, shared_kdtree, divine_exe, has_lslib
                ): in_path
                for in_path, dest_dir in self.export_plan
            }

            for fut in as_completed(future_to_path):
                in_path = future_to_path[fut]
                fname = os.path.basename(in_path)
                if self._cancel_event.is_set():
                    fut.cancel()
                    continue

                done_count += 1
                try:
                    status_code, res_msg = fut.result()
                    if status_code == "ok":
                        ok_count += 1
                        self.item_processed.emit(done_count, total, "ok", res_msg)
                    elif status_code == "skip":
                        skip_count += 1
                        self.item_processed.emit(done_count, total, "skip", res_msg)
                except Exception as e:
                    err_count += 1
                    self.item_processed.emit(done_count, total, "error", f"{fname}: {e}")

        self.batch_finished.emit(ok_count, skip_count, err_count, self._cancel_event.is_set())
# ==============================================================================
# ==================== ЧАСТЬ 50: МУЛЬТИ-ПОТОК И ЗАПУСК ПРИЛОЖЕНИЯ ==============
# ==============================================================================
class MultiBodyBatchWorker(QThread):
    """Multi-threaded worker for batch-morphing outfits across multiple body types sequentially."""
    item_processed = pyqtSignal(int, int, str, str)
    batch_finished = pyqtSignal(int, int, int, bool)

    def __init__(self, jobs, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self._cancel_event = threading.Event()

    def request_cancel(self):
        self._cancel_event.set()

    def run(self):
        divine_exe = find_divine_exe()
        has_lslib = bool(divine_exe or find_lslib_dll())
        ensure_gr2_patcher_built()

        total = sum(len(job.get('export_plan', [])) for job in self.jobs)
        ok_count = 0
        skip_count = 0
        err_count = 0
        done_count = 0
        max_workers = max(1, min(6, os.cpu_count() or 1))

        for job in self.jobs:
            if self._cancel_event.is_set():
                break

            body_stem = job.get('body_stem', 'Unknown')
            export_plan = job.get('export_plan', [])
            if not export_plan:
                continue

            bind_source_verts = job['bind_source_verts']
            preset_body_delta = job.get('preset_body_delta')
            morph_snapshots = job.get('morph_snapshots', [])

            helper = BatchMorphWorker(
                export_plan=export_plan,
                bind_source_verts=bind_source_verts,
                preset_body_delta=preset_body_delta,
                morph_snapshots=morph_snapshots
            )
            helper._cancel_event = self._cancel_event
            shared_kdtree = cKDTree(bind_source_verts)

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                future_to_path = {
                    executor.submit(
                        helper._process_single_item, in_path, dest_dir, shared_kdtree, divine_exe, has_lslib
                    ): in_path
                    for in_path, dest_dir in export_plan
                }

                for fut in as_completed(future_to_path):
                    in_path = future_to_path[fut]
                    fname = os.path.basename(in_path)
                    if self._cancel_event.is_set():
                        fut.cancel()
                        continue

                    done_count += 1
                    try:
                        status_code, res_msg = fut.result()
                        if status_code == "ok":
                            ok_count += 1
                            self.item_processed.emit(done_count, total, "ok", f"[{body_stem}] {res_msg}")
                        elif status_code == "skip":
                            skip_count += 1
                            self.item_processed.emit(done_count, total, "skip", f"[{body_stem}] {res_msg}")
                    except Exception as e:
                        err_count += 1
                        self.item_processed.emit(done_count, total, "error", f"[{body_stem}] {fname}: {e}")

        self.batch_finished.emit(ok_count, skip_count, err_count, self._cancel_event.is_set())


if __name__ == "__main__":
    app = _APP_INSTANCE
    window = MorphEditorWindow()
    window.show()
    if _SPLASH is not None:
        _SPLASH.close()
        _SPLASH.deleteLater()
    sys.exit(app.exec_())

