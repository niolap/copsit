#!/usr/bin/env python3
"""
Copsit Client Builder - Creates self-contained executable

Usage:
    python build_client.py --output-dir ./dist --backend-url https://app.copsit.com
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
# Build script - no ML dependencies needed
import re

class CopsitClientBuilder:
    def __init__(self, output_dir="./dist", backend_url="https://app.copsit.com", version="dev"):
        self.output_dir = Path(output_dir)
        self.backend_url = backend_url
        self.version = version
        self.build_dir = Path("./build_temp")
        
        # Ensure directories exist
        self.build_dir.mkdir(exist_ok=True)
        self.output_dir.mkdir(exist_ok=True)
    
    
    def _create_client_with_config(self):
        """Create modified client script with embedded configuration"""
        client_source = Path("copsit.py")
        if not client_source.exists():
            raise FileNotFoundError("copsit.py not found in current directory")
        
        # Read original client
        with client_source.open('r', encoding='utf-8') as f:
            client_code = f.read()
        
        # Modify client code for packaged version
        modified_client = self._modify_client_for_packaging(client_code)
        
        # Write modified client to build directory
        packaged_client = self.build_dir / "copsit_packaged.py"
        with packaged_client.open('w', encoding='utf-8') as f:
            f.write(modified_client)
        
        return packaged_client
    
    def _modify_client_for_packaging(self, client_code):
        """Modify client code for packaging with backend URL configuration and version"""
        
        # Replace backend URL initialization to use environment variable
        client_code = client_code.replace(
            'self.backend_url = "http://localhost:8000"',
            f'self.backend_url = os.getenv("COPSIT_BACKEND_URL", "{self.backend_url}")'
        )
        
        # Replace version placeholder with actual version
        client_code = client_code.replace(
            'VERSION = "__VERSION_PLACEHOLDER__"',
            f'VERSION = "{self.version}"'
        )
        
        return client_code
    
    def _create_pyinstaller_spec(self, client_script):
        """Create PyInstaller spec file for building executable"""
        spec_content = f'''# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['{client_script.absolute()}'],
    pathex=[],
    binaries=[],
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
        'rich',
        'rich.console',
        'rich.table',
        'requests',
        'decimal',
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
        'sentence_transformers',
        'sklearn',
        'pymupdf',
        'chromadb',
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
    console=True,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
'''
        
        spec_file = self.build_dir / "copsit.spec"
        with spec_file.open('w') as f:
            f.write(spec_content)
        
        return spec_file
    
    def build_executable(self):
        """Build the final executable using PyInstaller"""
        print("\n🔨 Building executable with PyInstaller...")
        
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
            result = subprocess.run(cmd, cwd=str(self.build_dir.absolute()), capture_output=True, text=True, timeout=1800)  # 30 min timeout
            
            if result.returncode == 0:
                print("✅ PyInstaller build successful")
                
                # Move executable to output directory
                built_exe = self.build_dir / "dist" / "copsit"
                final_exe = self.output_dir / "copsit"
                
                if built_exe.exists():
                    shutil.move(str(built_exe), str(final_exe))
                    print(f"✅ Executable created: {final_exe}")
                    
                    # Make executable
                    os.chmod(final_exe, 0o755)
                    
                    return final_exe
                else:
                    print(f"❌ Built executable not found at {built_exe}")
                    return None
            else:
                print(f"❌ PyInstaller failed with return code {result.returncode}")
                print("STDOUT:", result.stdout)
                print("STDERR:", result.stderr)
                return None
                
        except subprocess.CalledProcessError as e:
            print(f"❌ PyInstaller execution failed: {e}")
            return None
    
    def create_build_info(self, executable_path=None):
        """Create build information file"""
        build_info = {
            "build_date": datetime.now().isoformat(),
            "backend_url": self.backend_url,
            "executable_path": str(executable_path) if executable_path else None,
            "python_version": sys.version,
            "builder_version": "2.0.0"
        }
        
        info_file = self.output_dir / "build_info.json"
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
        """Main build process"""
        print("🚀 Starting Copsit client build process...")
        print(f"📦 Version: {self.version}")
        print(f"🌐 Backend URL: {self.backend_url}")
        print(f"📦 Output directory: {self.output_dir}")
        
        try:
            # Build executable
            executable_path = self.build_executable()
            if not executable_path:
                raise RuntimeError("Failed to build executable")
            
            # Create build info
            self.create_build_info(executable_path)
            
            # Display summary
            print("\n" + "="*60)
            print("🎉 BUILD COMPLETE!")
            print("="*60)
            print(f"📦 Executable: {executable_path}")
            print(f"📊 Size: {executable_path.stat().st_size / (1024*1024):.1f} MB")
            print(f"🔢 Version: {self.version}")
            print(f"🌐 Backend URL: {self.backend_url}")
            print("\nUsage:")
            print(f"  {executable_path} --version")
            print(f"  {executable_path} connect --host <host> --port <port> --service <service> --user <user>")
            print("\nEnvironment variables:")
            print("  COPSIT_BACKEND_URL - Override backend URL")
            print("  ORACLE_CLIENT_LIB_DIR - Oracle Instant Client path (Oracle 11.2 support)")
            print("  TNS_ADMIN - Oracle network configuration directory")
            print("\nNote: RAG/documentation now handled by backend server")
            print("="*60)
            
            return True
            
        except Exception as e:
            print(f"\n❌ Build failed: {e}")
            return False
        finally:
            # Always cleanup
            self.cleanup()


def main():
    parser = argparse.ArgumentParser(
        description="Build self-contained Copsit client executable"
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
        '--version',
        default=None,
        help='Version string to embed in executable (default: read from VERSION file)'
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
    
    # Check if PyInstaller is available
    try:
        import PyInstaller
    except ImportError:
        print("❌ Error: PyInstaller is required but not installed")
        print("Install with: pip install pyinstaller")
        sys.exit(1)
    
    # Create builder and run
    builder = CopsitClientBuilder(
        output_dir=args.output_dir,
        backend_url=args.backend_url,
        version=args.version
    )
    
    success = builder.build()
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()