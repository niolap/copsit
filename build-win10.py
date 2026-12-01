#!/usr/bin/env python3
"""
Copsit Client Builder for Windows 10+ - Creates self-contained executable with Oracle Instant Client

Requirements:
1. Download Oracle Instant Client from: https://www.oracle.com/database/technologies/instant-client/winx64-64-downloads.html
2. Extract to ./oracle-instant-client/ directory
3. Run this script on Windows with PyInstaller installed

Usage:
    python build-win10.py --output-dir ./dist --backend-url https://app.copsit.com
"""

import argparse
import os
import sys
import shutil
import json
import tempfile
import subprocess
from pathlib import Path
from datetime import datetime

class CopsitWindowsClientBuilder:
    def __init__(self, output_dir="./dist", backend_url="https://app.copsit.com", oracle_client_dir="./oracle-instant-client", version="dev"):
        self.output_dir = Path(output_dir).resolve()
        self.backend_url = backend_url
        self.oracle_client_dir = Path(oracle_client_dir).resolve()
        self.version = version
        self.build_dir = Path("./build_temp_win").resolve()
        
        # Ensure directories exist
        self.build_dir.mkdir(exist_ok=True)
        self.output_dir.mkdir(exist_ok=True)
        
        # Check Oracle Instant Client
        self._check_oracle_instant_client()
        
        # Check icon file
        self._check_icon_file()
    
    def _check_oracle_instant_client(self):
        """Verify Oracle Instant Client is available"""
        print("🔍 Checking Oracle Instant Client...")
        
        if not self.oracle_client_dir.exists():
            print(f"❌ Oracle Instant Client directory not found: {self.oracle_client_dir}")
            print("\n📋 Setup Instructions:")
            print("1. Download Oracle Instant Client from:")
            print("   https://www.oracle.com/database/technologies/instant-client/winx64-64-downloads.html")
            print("2. Download 'Basic Package' (instantclient-basic-windows.x64-XX.X.X.X.Xdbru.zip)")
            print(f"3. Extract to: {self.oracle_client_dir.absolute()}")
            print("4. The directory should contain: oracledb19.dll, oracledbXX.dll, etc.")
            raise FileNotFoundError("Oracle Instant Client not found")
        
        # Check for essential DLLs
        essential_files = [
            "oracledb*.dll",  # Pattern for different versions
            "oci.dll",
            "oraons.dll"
        ]
        
        found_files = []
        for pattern in essential_files:
            matches = list(self.oracle_client_dir.glob(pattern))
            if matches:
                found_files.extend(matches)
            elif pattern == "oci.dll" or pattern == "oraons.dll":
                # These are required
                dll_files = list(self.oracle_client_dir.glob("*.dll"))
                if not dll_files:
                    print(f"❌ No DLL files found in {self.oracle_client_dir}")
                    raise FileNotFoundError("Oracle Instant Client DLLs not found")
        
        if found_files:
            print(f"✅ Oracle Instant Client found: {len(found_files)} DLL files")
            for dll in sorted(found_files)[:5]:  # Show first 5
                print(f"   - {dll.name}")
            if len(found_files) > 5:
                print(f"   ... and {len(found_files) - 5} more")
        else:
            print(f"⚠️  Warning: Minimal Oracle DLLs found in {self.oracle_client_dir}")
    
    def _check_icon_file(self):
        """Check if logo.ico exists for executable icon"""
        icon_path = Path(__file__).parent / "logo.ico"
        print(f"🎨 Checking icon file: {icon_path}")
        
        if icon_path.exists():
            print(f"✅ Icon found: {icon_path} ({icon_path.stat().st_size} bytes)")
        else:
            print(f"⚠️  Icon not found: {icon_path}")
            print("   The executable will use the default Python icon.")
            print("   To add a custom icon, place logo.ico in the project directory.")
    
    def _create_client_with_config(self):
        """Create modified client script with embedded configuration"""
        client_source = Path("copsit.py")
        if not client_source.exists():
            raise FileNotFoundError("copsit.py not found in current directory")
        
        # Read original client
        with client_source.open('r', encoding='utf-8') as f:
            client_code = f.read()
        
        # Modify client code for Windows packaging
        modified_client = self._modify_client_for_windows_packaging(client_code)
        
        # Write modified client to build directory
        packaged_client = self.build_dir / "copsit_windows.py"
        with packaged_client.open('w', encoding='utf-8') as f:
            f.write(modified_client)
        
        return packaged_client
    
    def _modify_client_for_windows_packaging(self, client_code):
        """Modify client code for Windows packaging"""
        
        # Replace backend URL with production URL
        client_code = client_code.replace(
            'self.backend_url = "http://localhost:8000"',
            f'self.backend_url = os.getenv("COPSIT_BACKEND_URL", "{self.backend_url}")'
        )
        
        # Replace version placeholder with actual version
        client_code = client_code.replace(
            'VERSION = "__VERSION_PLACEHOLDER__"',
            f'VERSION = "{self.version}"'
        )
        
        # Add Oracle Client DLL path setup for Windows
        oracle_setup = '''
import platform
import sys

# Windows Oracle Instant Client setup
if platform.system() == "Windows":
    # For PyInstaller, Oracle DLLs are in the same directory as executable
    if getattr(sys, 'frozen', False):
        # Running as PyInstaller executable
        oracle_client_path = os.path.dirname(sys.executable)
        os.environ['PATH'] = oracle_client_path + os.pathsep + os.environ.get('PATH', '')
    else:
        # Running as script - look for local Oracle client
        oracle_client_path = os.path.join(os.path.dirname(__file__), 'oracle-instant-client')
        if os.path.exists(oracle_client_path):
            os.environ['PATH'] = oracle_client_path + os.pathsep + os.environ.get('PATH', '')

'''
        
        # Insert Oracle setup after imports
        import_end = client_code.find('# Global constants')
        if import_end == -1:
            import_end = client_code.find('def convert_to_json_serializable')
        
        if import_end != -1:
            client_code = client_code[:import_end] + oracle_setup + '\n' + client_code[import_end:]
        
        return client_code
    
    def _create_pyinstaller_spec(self, client_script):
        """Create PyInstaller spec file for Windows build with Oracle Client"""
        
        # Get Oracle DLL files
        oracle_dlls = list(self.oracle_client_dir.glob("*.dll"))
        oracle_binaries = []
        
        for dll in oracle_dlls:
            oracle_binaries.append(f"({repr(str(dll))}, '.')")
        
        oracle_binaries_str = ",\n        ".join(oracle_binaries)
        
        spec_content = f'''# -*- mode: python ; coding: utf-8 -*-
# Copsit Windows Client PyInstaller Spec

import os
from pathlib import Path

block_cipher = None

a = Analysis(
    [{repr(str(client_script.absolute()))}],
    pathex=[],
    binaries=[
        # Oracle Instant Client DLLs
        {oracle_binaries_str}
    ],
    datas=[],
    hiddenimports=[
        'oracledb',
        'cryptography',
        'cryptography.hazmat.primitives.kdf',
        'cryptography.hazmat.primitives.kdf.pbkdf2', 
        'cryptography.hazmat.primitives.hashes',
        'cryptography.hazmat.backends.openssl',
        'prompt_toolkit',
        'prompt_toolkit.history',
        'prompt_toolkit.auto_suggest',
        'prompt_toolkit.key_binding',
        'rich',
        'rich.console',
        'rich.table',
        'requests',
        'decimal',
        'asyncio',
        'concurrent.futures',
        # Standard library modules needed by oracledb
        'uuid',
        'hashlib',
        'hmac',
        'base64',
        'json',
        'urllib',
        'urllib.parse',
        'urllib.request',
        'ssl',
        'socket',
        'datetime',
        'time',
        'threading',
        'struct',
        'binascii',
        # Windows-specific
        'ctypes',
        'ctypes.wintypes',
        'msvcrt'
    ],
    excludes=[
        'tkinter',
        'matplotlib',
        'IPython',
        'jupyter',
        'notebook',
        'pandas',
        'scipy',
        'numpy',
        'PIL',
        'cv2',
        'torch',
        'transformers',
        'sklearn'
    ],
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='copsit',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,  # Keep console for DBA users
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon={repr(str((Path(__file__).parent / 'logo.ico').resolve()))}
)
'''
        
        spec_file = self.build_dir / "copsit-windows.spec"
        with spec_file.open('w') as f:
            f.write(spec_content)
        
        return spec_file
    
    def build_executable(self):
        """Build the Windows executable using PyInstaller"""
        print("\\n🔨 Building Windows executable with PyInstaller...")
        
        # Create modified client
        client_script = self._create_client_with_config()
        print(f"✅ Modified client created: {client_script}")
        
        # Create PyInstaller spec
        spec_file = self._create_pyinstaller_spec(client_script)
        print(f"✅ PyInstaller spec created: {spec_file}")
        
        # Run PyInstaller
        try:
            cmd = [
                sys.executable, "-m", "PyInstaller",
                "--clean",
                "--noconfirm",
                str(spec_file.absolute())
            ]
            
            print(f"Running: {' '.join(cmd)}")
            print(f"Working directory: {self.build_dir.absolute()}")
            
            result = subprocess.run(
                cmd, 
                cwd=str(self.build_dir.absolute()), 
                capture_output=True, 
                text=True, 
                timeout=1800  # 30 min timeout
            )
            
            if result.returncode == 0:
                print("✅ PyInstaller build successful")
                
                # Move executable to output directory
                built_exe = self.build_dir / "dist" / "copsit.exe"
                final_exe = self.output_dir / "copsit.exe"
                
                if built_exe.exists():
                    if final_exe.exists():
                        final_exe.unlink()  # Remove existing
                    shutil.move(str(built_exe), str(final_exe))
                    print(f"✅ Executable created: {final_exe}")
                    
                    # Create ZIP package for distribution
                    zip_file = self._create_zip_package(final_exe)
                    
                    return final_exe
                else:
                    print(f"❌ Built executable not found at {built_exe}")
                    return None
            else:
                print(f"❌ PyInstaller failed with return code {result.returncode}")
                print("STDOUT:", result.stdout)
                print("STDERR:", result.stderr)
                return None
                
        except subprocess.TimeoutExpired:
            print("❌ PyInstaller build timed out (30 minutes)")
            return None
        except Exception as e:
            print(f"❌ PyInstaller execution failed: {e}")
            return None
    
    def _create_zip_package(self, executable_path):
        """Create ZIP package with executable and documentation for Windows distribution"""
        import zipfile
        
        print("📦 Creating ZIP package for distribution...")
        
        zip_path = self.output_dir / "copsit-windows.zip"
        readme_content = f"""Copsit Oracle DBA Assistant - Windows Client
{datetime.now().strftime('%Y-%m-%d')}

INSTALLATION:
1. Extract this ZIP file to a folder (e.g. C:\\copsit)
2. Double-click copsit.exe to start

USAGE:
- Double-click: Interactive setup mode
- Command line: copsit.exe connect --host <host> --port <port> --service <service> --user <user>

WINDOWS SECURITY WARNING:
When you first run copsit.exe, Windows may show a security warning:
"Windows protected your PC - Unknown publisher"

This is normal for new software. To proceed:
1. Click "More info"
2. Click "Run anyway"

This warning appears because the software is not yet code-signed.
Your antivirus may also scan the file - this is normal.

REQUIREMENTS:
- Windows 10 or later (64-bit)
- No Oracle client installation required

SUPPORT:
- Website: {self.backend_url}
- Email: support@copsit.com

ENVIRONMENT VARIABLES:
- COPSIT_BACKEND_URL: Override backend URL (default: {self.backend_url})
"""
        
        try:
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
                # Add executable
                zipf.write(executable_path, "copsit.exe")
                
                # Add README
                readme_info = zipfile.ZipInfo("README.txt")
                readme_info.external_attr = 0o644 << 16  # File permissions
                zipf.writestr(readme_info, readme_content)
                
            print(f"✅ ZIP package created: {zip_path} ({zip_path.stat().st_size / (1024*1024):.1f} MB)")
            return zip_path
            
        except Exception as e:
            print(f"⚠️  Failed to create ZIP package: {e}")
            print("   Executable is still available for manual packaging")
            return None
    
    def create_build_info(self, executable_path=None):
        """Create Windows build information file"""
        build_info = {
            "build_date": datetime.now().isoformat(),
            "backend_url": self.backend_url,
            "executable_path": str(executable_path) if executable_path else None,
            "python_version": sys.version,
            "builder_version": "2.0.0-windows",
            "platform": "Windows 10+",
            "oracle_instant_client": str(self.oracle_client_dir.absolute()),
            "oracle_dlls_bundled": len(list(self.oracle_client_dir.glob("*.dll")))
        }
        
        info_file = self.output_dir / "build_info_windows.json"
        with info_file.open('w') as f:
            json.dump(build_info, f, indent=2)
        
        print(f"✅ Build info saved: {info_file}")
        return info_file
    
    def cleanup(self):
        """Clean up temporary build files"""
        if self.build_dir.exists():
            shutil.rmtree(self.build_dir)
            print("✅ Temporary build files cleaned up")
    
    def build(self):
        """Main Windows build process"""
        print("🚀 Starting Copsit Windows client build process...")
        print(f"📦 Version: {self.version}")
        print(f"🌐 Backend URL: {self.backend_url}")
        print(f"📦 Output directory: {self.output_dir}")
        print(f"🗃️  Oracle Client: {self.oracle_client_dir}")
        
        try:
            # Build executable
            executable_path = self.build_executable()
            if not executable_path:
                raise RuntimeError("Failed to build Windows executable")
            
            # Create build info
            self.create_build_info(executable_path)
            
            # Display summary
            print("\\n" + "="*70)
            print("🎉 WINDOWS BUILD COMPLETE!")
            print("="*70)
            print(f"📦 Executable: {executable_path}")
            print(f"📊 Size: {executable_path.stat().st_size / (1024*1024):.1f} MB")
            print(f"🔢 Version: {self.version}")
            print(f"🌐 Backend URL: {self.backend_url}")
            print(f"🗃️  Oracle DLLs: {len(list(self.oracle_client_dir.glob('*.dll')))} bundled")
            print("\\n📋 Distribution Instructions:")
            print("1. Test the executable on a clean Windows machine")
            print("2. No Oracle client installation required on target machines")
            print("3. Executable works on Windows 10+ (64-bit)")
            print("\\n🖱️  Usage:")
            print("  - copsit.exe --version")
            print("  - Double-click: Interactive setup mode")
            print("  - Command line: copsit.exe connect --host ... --port ... --service ... --user ...")
            print("\\n🌐 Environment variables:")
            print("  COPSIT_BACKEND_URL - Override backend URL")
            print("  ORACLE_CLIENT_LIB_DIR - Oracle Instant Client path (Oracle 11.2 support)")
            print("  TNS_ADMIN - Oracle network configuration directory")
            print("="*70)
            
            return True
            
        except Exception as e:
            print(f"\\n❌ Windows build failed: {e}")
            return False
        finally:
            # Always cleanup
            self.cleanup()


def main():
    parser = argparse.ArgumentParser(
        description="Build self-contained Copsit client executable for Windows 10+"
    )
    parser.add_argument(
        '--output-dir',
        default='./dist',
        help='Output directory for the executable (default: ./dist)'
    )
    parser.add_argument(
        '--backend-url',
        default='https://app.copsit.com',
        help='Default backend URL (default: https://app.copsit.com)'
    )
    parser.add_argument(
        '--oracle-client-dir',
        default='./oracle-instant-client',
        help='Oracle Instant Client directory (default: ./oracle-instant-client)'
    )
    parser.add_argument(
        '--version',
        default=None,
        help='Version string to embed in executable (default: auto-detect from git)'
    )
    
    args = parser.parse_args()
    
    # Read version from VERSION file if not provided
    if args.version is None:
        try:
            version_file = Path("VERSION")
            if version_file.exists():
                args.version = version_file.read_text().strip()
            else:
                args.version = "unknown"
        except Exception as e:
            print(f"Warning: Could not read VERSION file: {e}")
            args.version = "unknown"
        
        print(f"Version from VERSION file: {args.version}")
    
    # Verify we're on Windows
    if os.name != 'nt':
        print("❌ This script is designed to run on Windows")
        print("For Linux builds, use build_client.py")
        sys.exit(1)
    
    # Check if PyInstaller is available
    try:
        import PyInstaller
    except ImportError:
        print("❌ Error: PyInstaller is required but not installed")
        print("Install with: pip install pyinstaller")
        sys.exit(1)
    
    # Create builder and run
    builder = CopsitWindowsClientBuilder(
        output_dir=args.output_dir,
        backend_url=args.backend_url,
        oracle_client_dir=args.oracle_client_dir,
        version=args.version
    )
    
    success = builder.build()
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()