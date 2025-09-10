import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import yt_dlp
import os
import sys
import threading
import subprocess
from pathlib import Path
import queue

class YouTubeDownloaderGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("🎥 YouTube Media Downloader")
        self.root.geometry("800x700")
        self.root.resizable(True, True)
        
        # Set modern colors
        self.colors = {
            'primary': '#2563EB',
            'secondary': '#F3F4F6',
            'success': '#10B981',
            'error': '#EF4444',
            'warning': '#F59E0B',
            'text': '#1F2937',
            'light_bg': '#F9FAFB'
        }
        
        # Configure modern style
        self.setup_styles()
        
        # Queue for thread communication
        self.log_queue = queue.Queue()
        self.root.after(100, self.process_log_queue)
        
        # Variables
        self.download_format = tk.StringVar(value="video")
        self.download_path = tk.StringVar(value=str(Path.home() / "Downloads"))
        self.quality = tk.StringVar(value="best")
        self.is_downloading = False
        
        self.create_widgets()
        self.check_dependencies()
    
    def setup_styles(self):
        """Setup modern styling"""
        style = ttk.Style()
        style.theme_use('clam')
        
        # Configure styles
        style.configure('Title.TLabel', font=('Segoe UI', 18, 'bold'), foreground=self.colors['primary'])
        style.configure('Heading.TLabel', font=('Segoe UI', 12, 'bold'), foreground=self.colors['text'])
        style.configure('Modern.TButton', font=('Segoe UI', 10), padding=(10, 8))
        style.configure('Success.TButton', background=self.colors['success'])
        style.configure('Primary.TButton', background=self.colors['primary'])
        style.configure('Black.TLabelframe', font=('Segoe UI', 10, 'bold'))
        style.configure('Status.TLabel', font=('Segoe UI', 9))
        
        # Map button colors
        style.map('Success.TButton', background=[('active', '#059669')])
        style.map('Primary.TButton', background=[('active', '#1D4ED8')])
    
    def create_widgets(self):
        # Create main canvas and scrollbar for better layout
        canvas = tk.Canvas(self.root, bg=self.colors['light_bg'])
        scrollbar = ttk.Scrollbar(self.root, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Main frame with padding
        main_frame = ttk.Frame(scrollable_frame, padding="20")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Configure grid weights
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        scrollable_frame.columnconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=1)
        
        # Header with icon and title
        header_frame = ttk.Frame(main_frame)
        header_frame.grid(row=0, column=0, columnspan=3, pady=(0, 30))
        
        title_label = ttk.Label(header_frame, text="🎥 YouTube Media Downloader", 
                               style='Title.TLabel')
        title_label.pack()
        
        subtitle_label = ttk.Label(header_frame, text="Download videos, audio, and playlists with ease", 
                                  font=('Segoe UI', 10), foreground='#6B7280')
        subtitle_label.pack(pady=(5, 0))
        
        # URL input section
        url_frame = ttk.LabelFrame(main_frame, text="🔗 YouTube URL", style='Black.TLabelframe', padding="15")
        url_frame.grid(row=1, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 20))
        url_frame.columnconfigure(0, weight=1)
        
        self.url_entry = ttk.Entry(url_frame, font=('Segoe UI', 11), width=70)
        self.url_entry.grid(row=0, column=0, sticky=(tk.W, tk.E), padx=(0, 10))
        
        paste_btn = ttk.Button(url_frame, text="📋 Paste", command=self.paste_url, 
                              style='Modern.TButton', width=10)
        paste_btn.grid(row=0, column=1)
        
        # URL type indicator
        self.url_type_label = ttk.Label(url_frame, text="", font=('Segoe UI', 9))
        self.url_type_label.grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))
        
        # Bind URL entry to check URL type
        self.url_entry.bind('<KeyRelease>', self.check_url_type)
        self.url_entry.bind('<FocusOut>', self.check_url_type)
        
        # Download format section
        format_frame = ttk.LabelFrame(main_frame, text="📼 Download Format", 
                                     style='Black.TLabelframe', padding="15")
        format_frame.grid(row=2, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 20))
        
        # Format options with icons
        format_options_frame = ttk.Frame(format_frame)
        format_options_frame.pack(fill=tk.X, pady=(0, 15))
        
        ttk.Radiobutton(format_options_frame, text="🎬 Video (MP4)", 
                       variable=self.download_format, value="video", 
                       style='Modern.TRadiobutton').pack(side=tk.LEFT, padx=(0, 20))
        
        ttk.Radiobutton(format_options_frame, text="🎵 Audio (MP3)", 
                       variable=self.download_format, value="audio",
                       style='Modern.TRadiobutton').pack(side=tk.LEFT, padx=(0, 20))
        
        ttk.Radiobutton(format_options_frame, text="📱 Both Formats", 
                       variable=self.download_format, value="both",
                       style='Modern.TRadiobutton').pack(side=tk.LEFT)
        
        # Quality and options
        options_frame = ttk.Frame(format_frame)
        options_frame.pack(fill=tk.X)
        
        ttk.Label(options_frame, text="⚙️ Quality:", font=('Segoe UI', 10)).pack(side=tk.LEFT)
        
        quality_combo = ttk.Combobox(options_frame, textvariable=self.quality, width=12, 
                                    state="readonly", font=('Segoe UI', 10))
        quality_combo['values'] = ('best', '1080p', '720p', '480p', '360p', '240p', 'worst')
        quality_combo.pack(side=tk.LEFT, padx=(10, 0))
        
        # Download path section
        path_frame = ttk.LabelFrame(main_frame, text="📁 Download Location", 
                                   style='Black.TLabelframe', padding="15")
        path_frame.grid(row=3, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 20))
        path_frame.columnconfigure(0, weight=1)
        
        path_input_frame = ttk.Frame(path_frame)
        path_input_frame.pack(fill=tk.X)
        path_input_frame.columnconfigure(0, weight=1)
        
        self.path_entry = ttk.Entry(path_input_frame, textvariable=self.download_path, 
                                   font=('Segoe UI', 10))
        self.path_entry.grid(row=0, column=0, sticky=(tk.W, tk.E), padx=(0, 10))
        
        browse_btn = ttk.Button(path_input_frame, text="📂 Browse", command=self.browse_path, 
                               style='Modern.TButton')
        browse_btn.grid(row=0, column=1)
        
        # Playlist options section
        playlist_frame = ttk.LabelFrame(main_frame, text="📜 Playlist Options", 
                                       style='Black.TLabelframe', padding="15")
        playlist_frame.grid(row=4, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 20))
        
        self.playlist_start = tk.StringVar(value="1")
        self.playlist_end = tk.StringVar(value="")
        
        playlist_controls = ttk.Frame(playlist_frame)
        playlist_controls.pack(fill=tk.X)
        
        ttk.Label(playlist_controls, text="🔢 Start from item:", 
                 font=('Segoe UI', 10)).pack(side=tk.LEFT)
        
        start_entry = ttk.Entry(playlist_controls, textvariable=self.playlist_start, 
                               width=8, font=('Segoe UI', 10))
        start_entry.pack(side=tk.LEFT, padx=(10, 20))
        
        ttk.Label(playlist_controls, text="🏁 End at item:", 
                 font=('Segoe UI', 10)).pack(side=tk.LEFT)
        
        end_entry = ttk.Entry(playlist_controls, textvariable=self.playlist_end, 
                             width=8, font=('Segoe UI', 10))
        end_entry.pack(side=tk.LEFT, padx=(10, 0))
        
        help_label = ttk.Label(playlist_frame, 
                              text="💡 Leave end empty to download all items from start position", 
                              font=('Segoe UI', 9), foreground='#6B7280')
        help_label.pack(pady=(10, 0))
        
        # Action buttons section
        button_frame = ttk.Frame(main_frame)
        button_frame.grid(row=5, column=0, columnspan=3, pady=20)
        
        self.download_btn = ttk.Button(button_frame, text="⬇️ Download", 
                                      command=self.start_download, 
                                      style='Success.TButton', width=15)
        self.download_btn.pack(side=tk.LEFT, padx=5)
        
        self.info_btn = ttk.Button(button_frame, text="ℹ️ Get Info", 
                                  command=self.get_info, 
                                  style='Primary.TButton', width=15)
        self.info_btn.pack(side=tk.LEFT, padx=5)
        
        clear_btn = ttk.Button(button_frame, text="🗑️ Clear Log", 
                              command=self.clear_log, 
                              style='Modern.TButton', width=15)
        clear_btn.pack(side=tk.LEFT, padx=5)
        
        # Status section
        status_frame = ttk.Frame(main_frame)
        status_frame.grid(row=6, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 10))
        status_frame.columnconfigure(1, weight=1)
        
        ttk.Label(status_frame, text="📊", font=('Segoe UI', 12)).grid(row=0, column=0, padx=(0, 10))
        
        self.progress_var = tk.StringVar(value="Ready to download")
        status_label = ttk.Label(status_frame, textvariable=self.progress_var, 
                                style='Status.TLabel')
        status_label.grid(row=0, column=1, sticky=tk.W)
        
        self.progress_bar = ttk.Progressbar(main_frame, mode='indeterminate', 
                                           style='Modern.Horizontal.TProgressbar')
        self.progress_bar.grid(row=7, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 20))
        
        # Log section
        log_frame = ttk.LabelFrame(main_frame, text="📋 Activity Log", 
                                  style='Black.TLabelframe', padding="10")
        log_frame.grid(row=8, column=0, columnspan=3, sticky=(tk.W, tk.E, tk.N, tk.S), pady=(0, 20))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        main_frame.rowconfigure(8, weight=1)
        
        self.log_text = scrolledtext.ScrolledText(log_frame, height=10, width=80, 
                                                 font=('Consolas', 9), wrap=tk.WORD,
                                                 bg='#F8FAFC', fg='#374151')
        self.log_text.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Pack the canvas and scrollbar
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Bind mousewheel to canvas
        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        canvas.bind_all("<MouseWheel>", _on_mousewheel)
    
    def paste_url(self):
        """Paste URL from clipboard"""
        try:
            clipboard_content = self.root.clipboard_get()
            self.url_entry.delete(0, tk.END)
            self.url_entry.insert(0, clipboard_content)
            self.check_url_type()
        except tk.TclError:
            messagebox.showwarning("Warning", "No content in clipboard")
    
    def check_url_type(self, event=None):
        """Check if URL is a playlist or single video"""
        url = self.url_entry.get().strip()
        if not url:
            self.url_type_label.config(text="", foreground="black")
            return
            
        if 'playlist' in url.lower() or 'list=' in url:
            self.url_type_label.config(text="📋 Playlist detected - Multiple videos will be downloaded", 
                                     foreground=self.colors['success'])
        elif 'youtube.com/watch' in url or 'youtu.be/' in url:
            self.url_type_label.config(text="🎥 Single video detected", 
                                     foreground=self.colors['primary'])
        elif url:
            self.url_type_label.config(text="⚠️ Please enter a valid YouTube URL", 
                                     foreground=self.colors['warning'])
        else:
            self.url_type_label.config(text="", foreground="black")
    
    def browse_path(self):
        """Browse for download directory"""
        path = filedialog.askdirectory(initialdir=self.download_path.get())
        if path:
            self.download_path.set(path)
    
    def log_message(self, message):
        """Add message to log queue"""
        self.log_queue.put(message)
    
    def process_log_queue(self):
        """Process messages from log queue"""
        try:
            while True:
                message = self.log_queue.get_nowait()
                self.log_text.insert(tk.END, f"{message}\n")
                self.log_text.see(tk.END)
                self.root.update_idletasks()
        except queue.Empty:
            pass
        self.root.after(100, self.process_log_queue)
    
    def clear_log(self):
        """Clear the log text"""
        self.log_text.delete(1.0, tk.END)
        self.log_message("🗑️ Log cleared")
    
    def validate_inputs(self):
        """Validate user inputs"""
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showerror("❌ Error", "Please enter a YouTube URL")
            return False
        
        if 'youtube.com' not in url and 'youtu.be' not in url:
            messagebox.showerror("❌ Error", "Please enter a valid YouTube URL")
            return False
        
        if not os.path.exists(self.download_path.get()):
            try:
                os.makedirs(self.download_path.get(), exist_ok=True)
                self.log_message(f"📁 Created directory: {self.download_path.get()}")
            except Exception as e:
                messagebox.showerror("❌ Error", f"Cannot create download directory: {e}")
                return False
        
        return True
    
    def get_ydl_opts(self):
        """Get yt-dlp options based on user selection"""
        download_path = self.download_path.get()
        
        # Base options
        ydl_opts = {
            'outtmpl': os.path.join(download_path, '%(playlist_index)s - %(title)s.%(ext)s'),
            'quiet': False,
            'no_warnings': False,
            'extract_flat': False,
            'writeinfojson': False,
            'writethumbnail': False,
        }
        
        # Add playlist options if specified
        playlist_start = self.playlist_start.get().strip()
        playlist_end = self.playlist_end.get().strip()
        
        if playlist_start and playlist_start.isdigit():
            ydl_opts['playliststart'] = int(playlist_start)
        
        if playlist_end and playlist_end.isdigit():
            ydl_opts['playlistend'] = int(playlist_end)
        
        # Format selection based on user choice
        format_choice = self.download_format.get()
        quality = self.quality.get()
        
        if format_choice == "video":
            # Fixed format selection for video
            if quality == 'best':
                ydl_opts['format'] = 'best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best'
            elif quality == 'worst':
                ydl_opts['format'] = 'worst[ext=mp4]/worst'
            else:
                # Specific quality (e.g., 720p)
                height = quality.replace('p', '')
                ydl_opts['format'] = f'best[height<={height}][ext=mp4]/bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}]'
                
        elif format_choice == "audio":
            ydl_opts['format'] = 'bestaudio/best'
            ydl_opts['postprocessors'] = [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '192',
            }]
        
        return ydl_opts, format_choice
    
    def download_progress_hook(self, d):
        """Progress hook for yt-dlp"""
        if d['status'] == 'downloading':
            try:
                filename = os.path.basename(d.get('filename', 'Unknown'))
                percent = d.get('_percent_str', 'N/A')
                speed = d.get('_speed_str', 'N/A')
                if len(filename) > 50:
                    filename = filename[:47] + "..."
                self.log_message(f"⬇️  {filename} | {percent} | {speed}")
            except:
                pass
        elif d['status'] == 'finished':
            filename = os.path.basename(d.get('filename', 'Unknown'))
            if len(filename) > 50:
                filename = filename[:47] + "..."
            self.log_message(f"✅ Completed: {filename}")
        elif d['status'] == 'error':
            self.log_message(f"❌ Error occurred during download")
    
    def get_info(self):
        """Get information about the URL without downloading"""
        if not self.validate_inputs():
            return
        
        def info_worker():
            try:
                self.progress_var.set("🔍 Getting information...")
                self.progress_bar.start()
                
                url = self.url_entry.get().strip()
                ydl_opts = {'quiet': True, 'no_warnings': True}
                
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info_dict = ydl.extract_info(url, download=False)
                    
                    if 'entries' in info_dict:  # Playlist
                        self.log_message("=" * 60)
                        self.log_message(f"📋 PLAYLIST: {info_dict.get('title', 'Unknown')}")
                        self.log_message(f"📊 Total videos: {len(info_dict['entries'])}")
                        self.log_message(f"👤 Uploader: {info_dict.get('uploader', 'Unknown')}")
                        self.log_message("📑 Video list:")
                        
                        valid_entries = [entry for entry in info_dict['entries'] if entry]
                        for i, entry in enumerate(valid_entries[:15], 1):
                            title = entry.get('title', 'Unknown')
                            duration = entry.get('duration', 0)
                            if duration:
                                duration_str = f"{duration//60}:{duration%60:02d}"
                            else:
                                duration_str = "Unknown"
                            self.log_message(f"   {i:2d}. {title} ({duration_str})")
                            
                        if len(valid_entries) > 15:
                            self.log_message(f"   ... and {len(valid_entries) - 15} more videos")
                        self.log_message("=" * 60)
                    else:  # Single video
                        duration = info_dict.get('duration', 0)
                        if duration:
                            duration_str = f"{duration//60}:{duration%60:02d}"
                        else:
                            duration_str = "Unknown"
                            
                        self.log_message("=" * 60)
                        self.log_message(f"🎥 VIDEO: {info_dict.get('title', 'Unknown')}")
                        self.log_message(f"⏱️  Duration: {duration_str}")
                        self.log_message(f"👤 Uploader: {info_dict.get('uploader', 'Unknown')}")
                        self.log_message(f"👁️  Views: {info_dict.get('view_count', 'Unknown'):,}")
                        self.log_message(f"📅 Upload date: {info_dict.get('upload_date', 'Unknown')}")
                        self.log_message("=" * 60)
                
                self.progress_var.set("✅ Information retrieved successfully")
                
            except Exception as e:
                self.log_message(f"❌ Error getting info: {str(e)}")
                self.progress_var.set("❌ Error getting information")
            finally:
                self.progress_bar.stop()
        
        threading.Thread(target=info_worker, daemon=True).start()
    
    def start_download(self):
        """Start the download process"""
        if self.is_downloading:
            messagebox.showwarning("⚠️ Warning", "Download already in progress!")
            return
        
        if not self.validate_inputs():
            return
        
        self.is_downloading = True
        self.download_btn.config(state='disabled', text="⏳ Downloading...")
        self.info_btn.config(state='disabled')
        threading.Thread(target=self.download_worker, daemon=True).start()
    
    def download_worker(self):
        """Worker thread for downloading"""
        try:
            self.progress_var.set("🚀 Preparing download...")
            self.progress_bar.start()
            
            url = self.url_entry.get().strip()
            ydl_opts, format_choice = self.get_ydl_opts()
            
            # Add progress hook
            ydl_opts['progress_hooks'] = [self.download_progress_hook]
            
            self.log_message("=" * 60)
            self.log_message(f"🚀 Starting download from: {url}")
            self.log_message(f"📁 Download path: {self.download_path.get()}")
            self.log_message(f"🎯 Format: {format_choice.upper()}")
            self.log_message(f"⚙️ Quality: {self.quality.get()}")
            self.log_message("=" * 60)
            
            if format_choice == "both":
                # Download both video and audio separately
                self.log_message("📹 Downloading video files...")
                self.progress_var.set("📹 Downloading videos...")
                
                video_opts = ydl_opts.copy()
                if self.quality.get() == 'best':
                    video_opts['format'] = 'best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best'
                elif self.quality.get() == 'worst':
                    video_opts['format'] = 'worst[ext=mp4]/worst'
                else:
                    height = self.quality.get().replace('p', '')
                    video_opts['format'] = f'best[height<={height}][ext=mp4]/bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}]'
                
                video_opts['outtmpl'] = os.path.join(self.download_path.get(), '%(playlist_index)s - %(title)s [VIDEO].%(ext)s')
                
                with yt_dlp.YoutubeDL(video_opts) as ydl:
                    ydl.download([url])
                
                self.log_message("🎵 Downloading audio files...")
                self.progress_var.set("🎵 Downloading audio...")
                
                audio_opts = ydl_opts.copy()
                audio_opts['format'] = 'bestaudio/best'
                audio_opts['postprocessors'] = [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }]
                audio_opts['outtmpl'] = os.path.join(self.download_path.get(), '%(playlist_index)s - %(title)s [AUDIO].%(ext)s')
                
                with yt_dlp.YoutubeDL(audio_opts) as ydl:
                    ydl.download([url])
            else:
                # Single format download
                self.progress_var.set(f"⬇️ Downloading {format_choice}...")
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([url])
            
            self.log_message("=" * 60)
            self.log_message("🎉 Download completed successfully!")
            self.log_message("=" * 60)
            self.progress_var.set("🎉 Download completed!")
            messagebox.showinfo("🎉 Success", "Download completed successfully!")
            
        except Exception as e:
            error_msg = str(e)
            self.log_message("=" * 60)
            self.log_message(f"❌ Download failed: {error_msg}")
            self.log_message("=" * 60)
            self.progress_var.set("❌ Download failed")
            messagebox.showerror("❌ Error", f"Download failed:\n\n{error_msg}")
            
        finally:
            self.is_downloading = False
            self.download_btn.config(state='normal', text="⬇️ Download")
            self.info_btn.config(state='normal')
            self.progress_bar.stop()
    
    def check_dependencies(self):
        """Check and install required dependencies"""
        def check_worker():
            missing_deps = []
            
            self.log_message("🔍 Checking dependencies...")
            
            # Check yt-dlp
            try:
                import yt_dlp
                self.log_message("✅ yt-dlp is available")
            except ImportError:
                missing_deps.append("yt-dlp")
                self.log_message("❌ yt-dlp not found")
            
            # Check ffmpeg
            try:
                result = subprocess.run(['ffmpeg', '-version'], 
                                      capture_output=True, text=True, timeout=5)
                if result.returncode == 0:
                    self.log_message("✅ FFmpeg is available")
                else:
                    self.log_message("⚠️  FFmpeg not found - MP3 conversion may not work")
            except (subprocess.TimeoutExpired, FileNotFoundError):
                self.log_message("⚠️  FFmpeg not found - MP3 conversion may not work")
                self.log_message("💡 You can install FFmpeg from: https://ffmpeg.org/")
            
            if missing_deps:
                self.log_message("=" * 60)
                self.log_message(f"❌ Missing dependencies: {', '.join(missing_deps)}")
                response = messagebox.askyesno("📦 Missing Dependencies", 
                                             f"Missing: {', '.join(missing_deps)}\n\nWould you like to install them automatically?")
                if response:
                    self.install_dependencies(missing_deps)
                else:
                    self.log_message("⚠️  Please install missing dependencies manually")
            else:
                self.log_message("🎉 All dependencies are ready!")
                self.log_message("=" * 60)
        
        threading.Thread(target=check_worker, daemon=True).start()
    
    def install_dependencies(self, deps):
        """Install missing dependencies"""
        def install_worker():
            try:
                self.log_message("📦 Installing dependencies...")
                self.progress_var.set("📦 Installing dependencies...")
                for dep in deps:
                    self.log_message(f"📦 Installing {dep}...")
                    subprocess.check_call([sys.executable, "-m", "pip", "install", dep])
                    self.log_message(f"✅ {dep} installed successfully!")
                
                self.log_message("=" * 60)
                self.log_message("🎉 All dependencies installed successfully!")
                self.log_message("=" * 60)
                messagebox.showinfo("🎉 Success", "Dependencies installed successfully!")
                self.progress_var.set("✅ Dependencies installed")
                
            except Exception as e:
                error_msg = f"Failed to install dependencies: {str(e)}"
                self.log_message("=" * 60)
                self.log_message(f"❌ {error_msg}")
                self.log_message("=" * 60)
                messagebox.showerror("❌ Error", error_msg)
                self.progress_var.set("❌ Installation failed")
        
        threading.Thread(target=install_worker, daemon=True).start()

def main():
    root = tk.Tk()
    
    # Set application icon (if available)
    try:
        # You can add an icon file here
        # root.iconbitmap('icon.ico')
        pass
    except:
        pass
    
    app = YouTubeDownloaderGUI(root)
    
    # Center the window
    root.update_idletasks()
    x = (root.winfo_screenwidth() // 2) - (root.winfo_width() // 2)
    y = (root.winfo_screenheight() // 2) - (root.winfo_height() // 2)
    root.geometry(f"+{x}+{y}")
    
    # Set minimum size
    root.minsize(600, 500)
    
    root.mainloop()

if __name__ == "__main__":
    main()