import yt_dlp
import os
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from tkinter import ttk
from PIL import Image, ImageTk

class YTDownloaderGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("YouTube Media Downloader")
        self.root.geometry("480x340")
        self.root.resizable(False, False)
        try:
            icon_img = Image.open(os.path.join(os.path.dirname(__file__), "yt_icon.png"))
            icon_img = icon_img.resize((32, 32), Image.ANTIALIAS)
            self.icon = ImageTk.PhotoImage(icon_img)
            icon_label = tk.Label(root, image=self.icon)
            icon_label.place(x=10, y=10)
        except Exception:
            self.icon = None
        title_lbl = tk.Label(root, text="YouTube Media Downloader", font=("Segoe UI", 16, "bold"))
        title_lbl.place(x=60, y=10)
        url_lbl = tk.Label(root, text="YouTube URL:", font=("Segoe UI", 11))
        url_lbl.place(x=20, y=60)
        self.url_entry = tk.Entry(root, width=45, font=("Segoe UI", 10))
        self.url_entry.place(x=120, y=62)
        type_lbl = tk.Label(root, text="Download Type:", font=("Segoe UI", 11))
        type_lbl.place(x=20, y=100)
        self.download_type = tk.StringVar(value="video")
        self.type_combo = ttk.Combobox(root, textvariable=self.download_type, state="readonly", font=("Segoe UI", 10), width=15)
        self.type_combo['values'] = ("video", "audio", "both")
        self.type_combo.place(x=140, y=102)
        dir_lbl = tk.Label(root, text="Save to:", font=("Segoe UI", 11))
        dir_lbl.place(x=20, y=140)
        self.dir_entry = tk.Entry(root, width=32, font=("Segoe UI", 10))
        self.dir_entry.place(x=100, y=142)
        self.dir_entry.insert(0, os.getcwd())
        browse_btn = tk.Button(root, text="Browse", command=self.browse_dir, font=("Segoe UI", 9))
        browse_btn.place(x=370, y=140)
        self.download_btn = tk.Button(root, text="Download", command=self.start_download, font=("Segoe UI", 11, "bold"), bg="#e53935", fg="white", width=12)
        self.download_btn.place(x=180, y=190)
        self.status_lbl = tk.Label(root, text="", font=("Segoe UI", 10), fg="#333")
        self.status_lbl.place(x=20, y=240)
        self.info_text = tk.Text(root, height=4, width=56, font=("Segoe UI", 9), state="disabled", bg="#f7f7f7")
        self.info_text.place(x=20, y=270)

    def browse_dir(self):
        dir_selected = filedialog.askdirectory()
        if dir_selected:
            self.dir_entry.delete(0, tk.END)
            self.dir_entry.insert(0, dir_selected)

    def start_download(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showerror("Error", "Please enter a YouTube URL.")
            return
        download_type = self.download_type.get()
        download_path = self.dir_entry.get().strip()
        self.status_lbl.config(text="Starting download...")
        self.info_text.config(state="normal")
        self.info_text.delete(1.0, tk.END)
        self.info_text.config(state="disabled")
        self.download_btn.config(state="disabled")
        threading.Thread(target=self.download_media, args=(url, download_type, download_path), daemon=True).start()

    def download_media(self, url, download_type, download_path):
        try:
            ydl_opts = {
                'outtmpl': os.path.join(download_path, '%(title)s.%(ext)s'),
                'quiet': True,
                'no_warnings': True,
            }
            if download_type == "video":
                ydl_opts['format'] = 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best'
            elif download_type == "audio":
                ydl_opts['format'] = 'bestaudio/best'
                ydl_opts['postprocessors'] = [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }]
            self.status_lbl.config(text="Fetching info...")
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info_dict = ydl.extract_info(url, download=False)
                title = info_dict.get('title', 'Unknown')
                duration = info_dict.get('duration', 'Unknown')
                uploader = info_dict.get('uploader', 'Unknown')
                self.info_text.config(state="normal")
                self.info_text.delete(1.0, tk.END)
                self.info_text.insert(tk.END, f"Title: {title}\nDuration: {duration} seconds\nUploader: {uploader}\n")
                self.info_text.config(state="disabled")
            # Download and check result
            success = False
            file_path = None
            if download_type == "both":
                self.status_lbl.config(text="Downloading video...")
                video_opts = ydl_opts.copy()
                video_opts['format'] = 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best'
                with yt_dlp.YoutubeDL(video_opts) as ydl:
                    ydl.download([url])
                self.status_lbl.config(text="Downloading audio...")
                audio_opts = ydl_opts.copy()
                audio_opts['format'] = 'bestaudio/best'
                audio_opts['postprocessors'] = [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }]
                with yt_dlp.YoutubeDL(audio_opts) as ydl:
                    ydl.download([url])
                success = True
                file_path = download_path
            else:
                self.status_lbl.config(text="Downloading...")
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([url])
                success = True
                file_path = download_path
            if success:
                self.status_lbl.config(text="Download complete!")
                self.info_text.config(state="normal")
                self.info_text.insert(tk.END, f"\nDownload finished. Saved to: {download_path}")
                self.info_text.config(state="disabled")
            self.download_btn.config(state="normal")
        except Exception as e:
            self.status_lbl.config(text=f"Error: {str(e)}")
            self.info_text.config(state="normal")
            self.info_text.delete(1.0, tk.END)
            self.info_text.insert(tk.END, "Possible solutions:\n- Check your URL\n- Try again later\n- Ensure you have FFmpeg installed for MP3 conversion\n")
            self.info_text.config(state="disabled")
            self.download_btn.config(state="normal")

def check_ffmpeg():
    try:
        import ffmpeg
    except ImportError:
        answer = messagebox.askyesno("FFmpeg", "FFmpeg is recommended for MP3 conversion. Install ffmpeg-python now?")
        if answer:
            try:
                import subprocess
                subprocess.check_call([sys.executable, "-m", "pip", "install", "ffmpeg-python"])
                messagebox.showinfo("FFmpeg", "FFmpeg installed successfully!")
            except Exception as e:
                messagebox.showerror("FFmpeg", f"Failed to install FFmpeg: {e}\nMP3 conversion might not work properly.")

if __name__ == "__main__":
    try:
        import yt_dlp
    except ImportError:
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    root = tk.Tk()
    check_ffmpeg()
    app = YTDownloaderGUI(root)
    root.mainloop()