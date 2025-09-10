import yt_dlp
import os
import sys

def get_user_choice():
    print("\nDownload options:")
    print("1. Download as video (MP4)")
    print("2. Download as audio (MP3)")
    print("3. Both video and audio")
    while True:
        choice = input("Enter your choice (1-3): ").strip()
        if choice in ['1', '2', '3']:
            return int(choice)
        print("Invalid choice. Please enter 1, 2, or 3.")

def download_media():
    print("YouTube Media Downloader (yt-dlp)")
    print("---------------------------------")
    
    while True:
        url = input("\nEnter YouTube URL (or 'q' to quit): ").strip()
        
        if url.lower() == 'q':
            print("Exiting...")
            break
            
        try:
            # Get user preferences
            choice = get_user_choice()
            download_path = input("Enter download directory (leave blank for current dir): ").strip()
            if not download_path:
                download_path = os.getcwd()
                
            # Common options
            ydl_opts = {
                'outtmpl': os.path.join(download_path, '%(title)s.%(ext)s'),
                'quiet': False,
                'no_warnings': False,
            }
            
            # Format selection based on user choice
            if choice == 1:  # Video only
                ydl_opts['format'] = 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best'
                print("\nDownloading video...")
            elif choice == 2:  # Audio only
                ydl_opts['format'] = 'bestaudio/best'
                ydl_opts['postprocessors'] = [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }]
                print("\nDownloading audio...")
            else:  # Both video and audio
                print("\nDownloading both video and audio...")
                # First download video
                video_opts = ydl_opts.copy()
                video_opts['format'] = 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best'
                with yt_dlp.YoutubeDL(video_opts) as ydl:
                    ydl.download([url])
                # Then download audio
                audio_opts = ydl_opts.copy()
                audio_opts['format'] = 'bestaudio/best'
                audio_opts['postprocessors'] = [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }]
                with yt_dlp.YoutubeDL(audio_opts) as ydl:
                    ydl.download([url])
                print("\nBoth downloads complete!")
                continue
                
            # Show video info and download
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info_dict = ydl.extract_info(url, download=False)
                print(f"\nTitle: {info_dict.get('title', 'Unknown')}")
                print(f"Duration: {info_dict.get('duration', 'Unknown')} seconds")
                print(f"Uploader: {info_dict.get('uploader', 'Unknown')}")
                
                ydl.download([url])
                
            print("\nDownload complete!")
            
        except Exception as e:
            print(f"\nError: {str(e)}")
            print("Possible solutions:")
            print("- Check your URL")
            print("- Try again later")
            print("- Ensure you have FFmpeg installed for MP3 conversion")
            print("\n")

def check_ffmpeg():
    try:
        import ffmpeg
    except ImportError:
        print("\nFFmpeg is recommended for MP3 conversion.")
        print("Would you like to install it? (y/n)")
        if input().strip().lower() == 'y':
            try:
                import subprocess
                subprocess.check_call([sys.executable, "-m", "pip", "install", "ffmpeg-python"])
                print("FFmpeg installed successfully!")
            except Exception as e:
                print(f"Failed to install FFmpeg: {e}")
                print("MP3 conversion might not work properly.")

if __name__ == "__main__":
    # Check if yt-dlp is installed
    try:
        import yt_dlp
    except ImportError:
        print("Installing required yt-dlp package...")
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    
    check_ffmpeg()
    download_media()