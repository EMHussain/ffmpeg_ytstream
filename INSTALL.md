# Installation Guide - Weather Banner Streaming System

## 🖥️ System Requirements

### Minimum Requirements:
- **OS**: Linux, Windows 10+, or macOS 10.14+
- **Python**: 3.8 or higher
- **RAM**: 2GB minimum, 4GB recommended
- **CPU**: Multi-core processor (2+ cores recommended)
- **Storage**: 1GB free space

### Recommended Requirements:
- **OS**: Linux Ubuntu 20.04+ or Windows 11
- **Python**: 3.9 or higher
- **RAM**: 8GB or more
- **CPU**: 4+ cores for optimal 25 FPS performance
- **Storage**: 5GB free space

## 🐍 Python Installation

### Windows:
```bash
# Download from python.org or use winget
winget install Python.Python.3.11

# Or use chocolatey
choco install python
```

### macOS:
```bash
# Using Homebrew
brew install python@3.11

# Or download from python.org
```

### Linux (Ubuntu/Debian):
```bash
sudo apt update
sudo apt install python3.11 python3.11-pip python3.11-venv
```

### Linux (CentOS/RHEL):
```bash
sudo yum install python3.11 python3.11-pip
# or
sudo dnf install python3.11 python3.11-pip
```

## 📦 Python Dependencies

### 1. Create Virtual Environment (Recommended):
```bash
# Navigate to project directory
cd upwork

# Create virtual environment
python3.11 -m venv venv

# Activate virtual environment
# On Windows:
venv\Scripts\activate
# On macOS/Linux:
source venv/bin/activate
```

### 2. Install Dependencies:
```bash
# Install from requirements.txt
pip install -r requirements.txt

# Or install manually:
pip install numpy>=1.21.0
pip install opencv-python>=4.5.0
pip install aiohttp>=3.8.0
pip install pytz>=2021.3
```

## 🎬 FFmpeg Installation

### Windows:
```bash
# Using chocolatey
choco install ffmpeg

# Using winget
winget install Gyan.FFmpeg

# Or download from https://ffmpeg.org/download.html
```

### macOS:
```bash
# Using Homebrew
brew install ffmpeg

# Or download from https://ffmpeg.org/download.html
```

### Linux (Ubuntu/Debian):
```bash
sudo apt update
sudo apt install ffmpeg
```

### Linux (CentOS/RHEL):
```bash
# Enable EPEL repository first
sudo yum install epel-release
sudo yum install ffmpeg

# Or using dnf
sudo dnf install ffmpeg
```

### Linux (Arch):
```bash
sudo pacman -S ffmpeg
```

## 🔧 Verification

### 1. Check Python Installation:
```bash
python --version
# Should show Python 3.8 or higher

pip --version
# Should show pip version
```

### 2. Check FFmpeg Installation:
```bash
ffmpeg -version
# Should show FFmpeg version and build info

ffplay -version
# Should show FFplay version (for preview mode)
```

### 3. Check Python Dependencies:
```bash
python -c "import numpy, cv2, aiohttp, pytz; print('All dependencies installed!')"
# Should print "All dependencies installed!" without errors
```

## 🚀 Quick Test

### 1. Test Banner Generator:
```bash
cd stream
python banner_raw.py
# Should start generating frames at 25 FPS
# Press Ctrl+C to stop
```

### 2. Test Full System:
```bash
cd stream
python strimlalistendur_50px.py
# Choose option 1 or 2 for local testing
```

## ❌ Common Issues & Solutions

### Issue: "opencv-python not found"
```bash
# Try alternative package
pip install opencv-python-headless

# Or install system dependencies first (Linux)
sudo apt install libgl1-mesa-glx libglib2.0-0
```

### Issue: "ffmpeg not found"
```bash
# Ensure FFmpeg is in PATH
# Windows: Restart terminal after installation
# Linux: sudo apt install ffmpeg
# macOS: brew install ffmpeg
```

### Issue: "Permission denied" (Linux/macOS)
```bash
# Use sudo for system-wide installation
sudo pip3 install -r requirements.txt

# Or use virtual environment (recommended)
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### Issue: "Python not found"
```bash
# Check PATH environment variable
# Windows: Add Python to PATH during installation
# Linux/macOS: Use python3 command instead of python
```

## 🔍 Performance Tuning

### For Better FPS:
1. **Close other applications** to free up CPU
2. **Use SSD storage** for faster file I/O
3. **Ensure adequate cooling** for sustained performance
4. **Monitor CPU usage** during operation

### Expected Performance:
- **Banner Generation**: 25 FPS (target)
- **CPU Usage**: 20-40% on 4-core system
- **Memory Usage**: 500MB-1GB
- **Disk I/O**: Minimal (mostly memory operations)

## 📚 Next Steps

After successful installation:
1. **Test banner performance** - should achieve 25 FPS
2. **Add your audio files** to `stream/musique/` folder
3. **Configure YouTube key** (optional) for live streaming
4. **Customize weather data** in JSON configuration files

## 🆘 Getting Help

If you encounter issues:
1. **Check system requirements** match your setup
2. **Verify all dependencies** are installed correctly
3. **Check error messages** for specific issues
4. **Ensure FFmpeg** is properly installed and in PATH
