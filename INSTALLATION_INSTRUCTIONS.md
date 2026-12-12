# Lycandrone Server Update Installation Instructions

## Prerequisites
- RDP connection established to remote machine (100.89.6.24)
- User `666` has administrator privileges
- Installer file available at: `C:\Users\Admin\Documents\Default Project\LaptopCCTV\dist\Lycandrone-Server-Setup-3.0.0.exe`
  or download it from https://github.com/kjunesh/LaptopCCTV/releases/latest

## Steps

### 1. Copy Installer to Remote Machine
1. Open File Explorer on the local machine (this machine)
2. Navigate to `C:\Users\Admin\Documents\Default Project\LaptopCCTV\dist\`
3. Copy the file `Lycandrone-Server-Setup-3.0.0.exe` 
4. Paste it into a shared folder accessible from the remote RDP session, such as:
   - `C:\Users\Public\` (recommended)
   - `C:\temp\`

### 2. Install on Remote Machine
1. On the remote machine via RDP:
   - Open Run dialog (Win+R) 
   - Type: `powershell -ExecutionPolicy Bypass -File "C:\Users\Public\install_and_check.ps1"`
   - Press Enter

### 3. Manual Installation (if PowerShell script doesn't work)
1. On the remote machine via RDP:
   - Navigate to `C:\Users\Public\`
    - Double-click on `Lycandrone-Server-Setup-3.0.0.exe` 
   - Follow installation prompts
   - When prompted, select "Run as administrator" if UAC appears

### 4. Verify Installation
After installation:
1. Restart the service if needed
2. Check that all required files are present
3. Verify that brightness, talkback, and zoom features work correctly
4. Confirm sounddevice import works in Python environment

## Expected Outcome
- Lycandrone Server 3.0.0 installed at `C:\Program Files\Lycandrone\`
- Service `LaptopCCTV` running as LocalSystem 
- All new features (brightness, talkback, zoom) available
- Camera and audio devices properly detected