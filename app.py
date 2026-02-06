from flask import Flask, render_template, request, Response, stream_with_context
import requests
import re
import yt_dlp

from datetime import datetime

app = Flask(__name__)

def format_duration(seconds):
    if not seconds: return None
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes:02d}:{seconds:02d}"

def format_date(date_str):
    if not date_str: return None
    try:
        dt = datetime.strptime(date_str, '%Y%m%d')
        return dt.strftime('%d %b %Y')
    except:
        return date_str

def clean_fb_url(url):
    """Membersihkan link FB share dan resolve redirect agar dapat diproses yt-dlp"""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
    }
    if '/share/' in url:
        try:
            resp = requests.get(url, headers=headers, allow_redirects=True, timeout=5)
            url = resp.url
        except:
            pass
            
    url = url.split('?')[0]
    return url

def get_fb_fallback(url):
    url = clean_fb_url(url)
    
    mobile_url = url.replace("www.facebook.com", "m.facebook.com")
    headers = {
        'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1',
    }
    try:
        response = requests.get(mobile_url, headers=headers, timeout=10, allow_redirects=True)
        html = response.text
        
        video_url = None
        is_video = False

        video_match = re.search(r'property="og:video"\s+content="([^"]+)"', html)
        if video_match:
            video_url = video_match.group(1).replace('&amp;', '&')
            is_video = True
        else:
            script_match = re.search(r'"(playable_url|browser_native_sd_url)":"([^"]+)"', html)
            if script_match:
                video_url = script_match.group(2).encode().decode('unicode-escape').replace(r'\/', '/')
                is_video = True

        img_match = re.search(r'property="og:image"\s+content="([^"]+)"', html)
        img_url = img_match.group(1).replace('&amp;', '&') if img_match else None
        
        if video_url or img_url:
            title_match = re.search(r'property="og:title"\s+content="([^"]+)"', html)
            og_title = title_match.group(1) if title_match else "Facebook Media"
            
            uploader = "Facebook User"
            title = og_title
            if " - " in og_title:
                parts = og_title.split(" - ", 1)
                uploader = parts[0]
                title = parts[1]

            return {
                'title': title,
                'uploader': uploader,
                'uploader_url': f"https://www.facebook.com/search/top/?q={uploader}",
                'thumbnail': img_url,
                'download_url': video_url if video_url else img_url,
                'is_video': is_video,
                'upload_date': "Baru-baru ini"
            }
    except:
        pass
    return None

@app.route('/download_file')
def download_file():
    """Proxy route untuk memaksa browser mendownload file (attachment)"""
    file_url = request.args.get('url')
    filename = request.args.get('filename', 'FB_Media')
    is_video = request.args.get('is_video', 'false').lower() == 'true'
    
    if not file_url:
        return "URL tidak ditemukan", 400

    try:
        resp = requests.get(file_url, stream=True, timeout=30)
        
        def generate():
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    yield chunk

        ext = "mp4" if is_video else "jpg"
        clean_filename = f"{filename.replace(' ', '_')[:30]}.{ext}"

        return Response(
            stream_with_context(generate()),
            headers={
                "Content-Disposition": f"attachment; filename={clean_filename}",
                "Content-Type": resp.headers.get("Content-Type", "application/octet-stream")
            }
        )
    except Exception as e:
        return f"Gagal mendownload: {str(e)}", 500

@app.route('/', methods=['GET', 'POST'])
def index():
    video_info = None
    private_error = False

    if request.method == 'POST':
        raw_url = request.form.get('url')
        if raw_url:
            url = clean_fb_url(raw_url)
            try:
                ydl_opts = {
                    'quiet': True,
                    'no_warnings': True,
                    'format': 'best',
                    'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
                    'nocheckcertificate': True,
                    'extractor_args': {'facebook': {'force_browser': True}},
                }
                
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    
                    download_link = info.get('url') or info.get('thumbnail')
                    if not download_link:
                        raise Exception("Link download tidak ditemukan.")

                    video_info = {
                        'title': info.get('title', 'Facebook Media'),
                        'uploader': info.get('uploader') or info.get('uploader_id', 'Facebook User'),
                        'uploader_url': info.get('uploader_url') or f"https://facebook.com/{info.get('uploader_id', '')}",
                        'thumbnail': info.get('thumbnail'),
                        'download_url': download_link,
                        'is_video': 'video' in info.get('ext', '') or (download_link and 'mp4' in str(download_link)),
                        'upload_date': format_date(info.get('upload_date')),
                        'duration': format_duration(info.get('duration')),
                        'views': f"{info.get('view_count', 0):,}".replace(',', '.'),
                        'likes': info.get('like_count'),
                        'comment_count': info.get('comment_count'),
                    }
            except Exception as e:
                print(f"ERROR: {str(e)}")
                fallback_info = get_fb_fallback(url)
                if fallback_info:
                    video_info = fallback_info
                else:
                    err_msg = str(e).lower()
                    clean_err = re.sub(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])', '', str(e))
                    
                    if any(word in err_msg for word in ["login", "private", "permission", "unavailable", "guest", "404", "not found", "unable", "parse", "data", "generic"]):
                        private_error = True
                    else:
                        video_info = {'error': f"Gagal memproses link: {clean_err[:100]}..."}

    return render_template('index.html', video=video_info, private_error=private_error)


if __name__ == '__main__':
    app.run(debug=True)