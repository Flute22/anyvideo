"""
AnyVideo Desktop — Universal Social Media & Video Downloader
A standalone desktop app built with CustomTkinter with full feature parity.
"""

import os
import sys
import re
import json
import threading
import subprocess
import platform
import shutil
import time
from datetime import datetime
from pathlib import Path
import webbrowser
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image
import requests
import yt_dlp
import instaloader

# ─── Resolve base paths for PyInstaller compatibility ────────────────────────
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_DOWNLOAD_DIR = os.path.join(BASE_DIR, 'downloads')
os.makedirs(DEFAULT_DOWNLOAD_DIR, exist_ok=True)

# ─── Locate an actual ffmpeg executable ──────────────────────────────────────
def _find_ffmpeg():
    executable = 'ffmpeg.exe' if platform.system() == 'Windows' else 'ffmpeg'
    candidates = []

    # 1. Check PyInstaller temporary directory (when running as packed single .exe)
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        candidates.append(os.path.join(sys._MEIPASS, executable))

    # 2. Check directory where .exe is located
    if getattr(sys, 'frozen', False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), executable))

    # 3. Check base directory and current working directory
    candidates.append(os.path.join(BASE_DIR, executable))
    candidates.append(os.path.join(os.getcwd(), executable))
    if '__file__' in globals():
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), executable))

    # 4. Check user application data directory ~/.anyvideo
    user_anyvideo = os.path.join(os.path.expanduser('~'), '.anyvideo')
    candidates.append(os.path.join(user_anyvideo, executable))

    # 5. System PATH
    sys_path = shutil.which('ffmpeg')
    if sys_path:
        candidates.append(sys_path)

    # 6. Standard OS directories
    if platform.system() == 'Windows':
        candidates.extend([
            os.path.expanduser(f'~/AppData/Local/Microsoft/WinGet/Links/{executable}'),
            os.path.expanduser(f'~/AppData/Local/Programs/ffmpeg/bin/{executable}'),
            r'C:\ffmpeg\bin\ffmpeg.exe',
            r'C:\Program Files\ffmpeg\bin\ffmpeg.exe',
        ])
    elif platform.system() == 'Darwin':
        candidates.extend(['/opt/homebrew/bin/ffmpeg', '/usr/local/bin/ffmpeg'])

    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return None

FFMPEG_PATH = _find_ffmpeg()
MAX_BULK_URLS = 50
APP_VERSION = '1.0.0'

# ─── Config / Settings Manager ────────────────────────────────────────────────
CONFIG_FILE = os.path.join(os.path.expanduser('~'), '.anyvideo_config.json')

class SettingsManager:
    """Manages persistent user settings."""
    DEFAULT_SETTINGS = {
        'download_dir': DEFAULT_DOWNLOAD_DIR,
        'default_quality': 'Best Available',
        'playback_mode': 'Best Quality (VLC recommended for 4K)',
        'download_subtitles': False,
        'subtitle_language': 'English',
        'cookies_path': '',
        'auto_check_updates': True,
    }

    @classmethod
    def load(cls):
        settings = dict(cls.DEFAULT_SETTINGS)
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                    saved = json.load(f)
                    settings.update(saved)
            except Exception:
                pass
        # Ensure download directory is valid
        if not os.path.exists(settings['download_dir']):
            try:
                os.makedirs(settings['download_dir'], exist_ok=True)
            except Exception:
                settings['download_dir'] = DEFAULT_DOWNLOAD_DIR
                os.makedirs(DEFAULT_DOWNLOAD_DIR, exist_ok=True)
        return settings

    @classmethod
    def save(cls, settings):
        try:
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=2)
            return True
        except Exception:
            return False

# Load initial settings
APP_SETTINGS = SettingsManager.load()
DOWNLOAD_DIR = APP_SETTINGS['download_dir']


def is_valid_url(url):
    """Restrict to http(s) URLs to avoid feeding local paths / other schemes."""
    return bool(re.match(r'^https?://', url.strip(), re.IGNORECASE))


# ═══════════════════════════════════════════════════════════════════════════════
# Universal Downloader Engine
# ═══════════════════════════════════════════════════════════════════════════════

class UniversalDownloader:
    """Download video and audio from multiple social and video platforms."""

    PLATFORM_INFO = {
        'youtube':    {'name': 'YouTube',     'icon': '▶',  'color': '#FF0000', 'badge': '▶  YouTube'},
        'instagram':  {'name': 'Instagram',   'icon': '📷', 'color': '#E1306C', 'badge': '📷  Instagram'},
        'tiktok':     {'name': 'TikTok',      'icon': '🎵', 'color': '#00F2EA', 'badge': '🎵  TikTok'},
        'twitter':    {'name': 'Twitter / X', 'icon': '🐦', 'color': '#1DA1F2', 'badge': '🐦  Twitter / X'},
        'facebook':   {'name': 'Facebook',    'icon': '📘', 'color': '#1877F2', 'badge': '📘  Facebook'},
        'reddit':     {'name': 'Reddit',      'icon': '🤖', 'color': '#FF4500', 'badge': '🤖  Reddit'},
        'twitch':     {'name': 'Twitch',      'icon': '🎮', 'color': '#9146FF', 'badge': '🎮  Twitch'},
        'pinterest':  {'name': 'Pinterest',   'icon': '📌', 'color': '#E60023', 'badge': '📌  Pinterest'},
        'linkedin':   {'name': 'LinkedIn',    'icon': '💼', 'color': '#0A66C2', 'badge': '💼  LinkedIn'},
        'snapchat':   {'name': 'Snapchat',    'icon': '👻', 'color': '#FFFC00', 'badge': '👻  Snapchat'},
        'vimeo':      {'name': 'Vimeo',       'icon': '📺', 'color': '#1AB7EA', 'badge': '📺  Vimeo'},
        'dailymotion':{'name': 'Dailymotion', 'icon': '🎬', 'color': '#0066DC', 'badge': '🎬  Dailymotion'},
        'soundcloud': {'name': 'SoundCloud',  'icon': '🎧', 'color': '#FF5500', 'badge': '🎧  SoundCloud'},
        'unknown':    {'name': 'Universal',   'icon': '🌐', 'color': '#F59E0B', 'badge': '🌐  Universal Web'},
    }

    _QUALITY_LIMITS = {
        'Best Available': None,
        '4K (2160p)': 2160,
        '1440p (2K)': 1440,
        '1080p (Full HD)': 1080,
        '720p (HD)': 720,
        '480p': 480,
        '360p': 360,
        'Audio Only (MP3)': None,
        'Audio Only (M4A)': None,
        'Audio Only (WAV)': None,
    }

    SUBTITLE_LANG_MAP = {
        'English': ['en', 'en-US', 'en-GB'],
        'Hindi': ['hi', 'hi-IN'],
        'Spanish': ['es', 'es-ES', 'es-MX'],
        'French': ['fr', 'fr-FR'],
        'German': ['de', 'de-DE'],
        'Japanese': ['ja', 'ja-JP'],
        'Korean': ['ko', 'ko-KR'],
        'Portuguese': ['pt', 'pt-BR', 'pt-PT'],
        'Russian': ['ru', 'ru-RU'],
        'Arabic': ['ar'],
        'All available': ['all'],
    }

    def detect_platform(self, url: str) -> str:
        """Detect the source platform from URL"""
        url_lower = url.lower()
        mapping = {
            'youtube':    ['youtube.com', 'youtu.be'],
            'instagram':  ['instagram.com'],
            'facebook':   ['facebook.com', 'fb.watch'],
            'twitter':    ['twitter.com', 'x.com'],
            'tiktok':     ['tiktok.com'],
            'pinterest':  ['pinterest.com', 'pin.it'],
            'linkedin':   ['linkedin.com'],
            'snapchat':   ['snapchat.com'],
            'reddit':     ['reddit.com', 'redd.it'],
            'twitch':     ['twitch.tv'],
            'vimeo':      ['vimeo.com'],
            'dailymotion':['dailymotion.com', 'dai.ly'],
            'soundcloud': ['soundcloud.com'],
        }
        for plat, domains in mapping.items():
            if any(d in url_lower for d in domains):
                return plat
        return 'unknown'

    @staticmethod
    def _safe_filename(name: str, max_len: int = 100) -> str:
        name = re.sub(r'[<>:"/\\|?*]', '_', name).strip()
        return name[:max_len]

    @staticmethod
    def _extract_instagram_shortcode(url: str):
        for pat in [r'/p/([^/?]+)', r'/reel/([^/?]+)', r'/tv/([^/?]+)']:
            m = re.search(pat, url)
            if m:
                return m.group(1)
        return None

    @staticmethod
    def _extract_instagram_username(url: str):
        m = re.search(r'instagram\.com/([^/?]+)', url)
        return m.group(1) if m else None

    @staticmethod
    def _count_subtitle_files(path: str) -> int:
        subtitle_exts = {'.srt', '.vtt', '.ass', '.lrc'}
        total = 0
        if os.path.exists(path):
            for root, _, files in os.walk(path):
                for name in files:
                    if os.path.splitext(name)[1].lower() in subtitle_exts:
                        total += 1
        return total

    def _youtube_subtitle_opts(self, language: str):
        langs = self.SUBTITLE_LANG_MAP.get(language, ['en', 'en-US', 'en-GB'])
        return {
            'writesubtitles': True,
            'writeautomaticsub': True,
            'subtitleslangs': langs,
            'subtitlesformat': 'srt/best',
        }

    def _build_format_attempts(self, quality: str, playback_mode: str):
        """Construct fallback format strings according to quality and mode."""
        is_audio_only = 'Audio Only' in quality
        if is_audio_only:
            return ['bestaudio/best', 'best']

        limit = self._QUALITY_LIMITS.get(quality)
        height = f'[height<={limit}]' if limit else ''

        if playback_mode == 'Windows Media Player (H.264 + AAC)':
            return [
                f'bestvideo{height}[vcodec^=avc1]+bestaudio[acodec^=mp4a]/best{height}[vcodec^=avc1][acodec^=mp4a]',
                f'bestvideo{height}[vcodec^=avc1]+bestaudio/best{height}[vcodec^=avc1]',
                f'best{height}[ext=mp4]/best{height}/best',
                'best',
            ]
        # Best Quality mode
        return [
            f'bestvideo{height}+bestaudio/best{height}/best',
            'bestvideo+bestaudio/best',
            'best',
        ]

    def _ydl_opts(self, path: str, template: str, fmt: str = 'best', is_audio: bool = False, audio_codec: str = 'mp3'):
        opts = {
            'outtmpl': os.path.join(path, template),
            'format': fmt,
            'ignoreerrors': True,
            'quiet': True,
            'no_warnings': True,
            'retries': 10,
            'fragment_retries': 10,
            'file_access_retries': 5,
            'extractor_retries': 5,
            'retry_sleep_functions': {'http': lambda n: 2 + n * 2},
            'socket_timeout': 60,
            'geo_bypass': True,
            'cachedir': False,
            'force_ipv4': True,
            'sleep_interval': 1,
            'max_sleep_interval': 4,
            'sleep_interval_requests': 1,
            'http_headers': {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Accept-Language': 'en-US,en;q=0.9',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                'Referer': 'https://www.google.com/',
            },
            'extractor_args': {
                'youtube': {
                    'player_client': ['default', 'web'],
                }
            },
            'downloader_args': {
                'ffmpeg_i': ['-reconnect', '1', '-reconnect_streamed', '1', '-reconnect_delay_max', '5']
            },
        }

        if FFMPEG_PATH:
            opts['ffmpeg_location'] = FFMPEG_PATH

        if is_audio:
            opts['postprocessors'] = [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': audio_codec,
                'preferredquality': '320',
            }]
        else:
            opts['merge_output_format'] = 'mp4'
            opts['postprocessor_args'] = {
                'ffmpeg': ['-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k']
            }

        return opts

    def download_youtube(self, url: str, path: str, progress_cb=None,
                         quality='Best Available', subtitles=False,
                         subtitle_language='English',
                         playback_mode='Best Quality (VLC recommended for 4K)',
                         cookies_path=None):
        """Download YouTube videos, shorts, playlists, or extract audio."""
        is_audio = 'Audio Only' in quality
        audio_codec = 'mp3' if 'MP3' in quality else ('m4a' if 'M4A' in quality else 'wav')

        format_attempts = self._build_format_attempts(quality, playback_mode)
        last_error = None

        template = '%(uploader)s - %(title)s.%(ext)s'

        for attempt_idx, fmt in enumerate(format_attempts):
            try:
                if attempt_idx > 0:
                    time.sleep(2 + attempt_idx * 2)

                opts = self._ydl_opts(path, template, fmt, is_audio=is_audio, audio_codec=audio_codec)

                if subtitles and not is_audio:
                    opts.update(self._youtube_subtitle_opts(subtitle_language))
                    opts.setdefault('postprocessors', []).append(
                        {'key': 'FFmpegSubtitlesConvertor', 'format': 'srt'}
                    )

                if cookies_path and os.path.exists(cookies_path):
                    opts['cookiefile'] = cookies_path

                if progress_cb:
                    opts['progress_hooks'] = [progress_cb]

                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)

                    if info is None:
                        raise yt_dlp.utils.DownloadError('Requested format is not available')

                    sub_count = self._count_subtitle_files(path) if (subtitles and not is_audio) else 0
                    sub_note = f' (+ {sub_count} subtitles)' if sub_count else ''

                    if 'entries' in info:
                        titles = [e.get('title', '?') for e in info['entries'] if e]
                        return {
                            'status': 'success',
                            'message': f'Downloaded {len(titles)} videos from playlist{sub_note}',
                            'title': info.get('title', 'YouTube Playlist'),
                            'path': path,
                            'type': 'playlist'
                        }

                    title = info.get('title', 'YouTube Video')
                    uploader = info.get('uploader', 'YouTube')
                    height = info.get('height', 0)
                    res_tag = f' ({height}p)' if height else (' (Audio)' if is_audio else '')

                    return {
                        'status': 'success',
                        'message': f'Downloaded: {title}{res_tag}{sub_note}',
                        'title': title,
                        'uploader': uploader,
                        'path': path,
                        'type': 'audio' if is_audio else 'video'
                    }

            except yt_dlp.utils.DownloadError as e:
                last_error = str(e)
                if any(x in last_error for x in ['Requested format', 'No video formats', 'Only images', 'Postprocessing']):
                    continue
                break
            except Exception as e:
                last_error = str(e)
                break

        return {'status': 'error', 'message': last_error or 'Unable to download YouTube video.'}

    def download_instagram(self, url: str, path: str, progress_cb=None, cookies_path=None, quality='Best Available'):
        """Download Instagram posts, reels, stories, or profiles with instaloader & yt-dlp fallback."""
        is_audio = 'Audio Only' in quality
        if is_audio:
            # Route to yt-dlp audio download
            return self._generic_download(url, path, 'Instagram Audio', 'Instagram_%(uploader)s_%(title)s.%(ext)s',
                                           progress_cb, is_audio=True, cookies_path=cookies_path)

        try:
            loader = instaloader.Instaloader(
                dirname_pattern=path,
                filename_pattern='{profile}_{mediaid}_{date_utc}',
                download_videos=True,
                download_video_thumbnails=False,
                download_geotags=False,
                download_comments=False,
                save_metadata=True,
                compress_json=False,
            )
            if '/stories/' in url:
                username = self._extract_instagram_username(url)
                if username:
                    profile = instaloader.Profile.from_username(loader.context, username)
                    for story in loader.get_stories([profile.userid]):
                        for item in story.get_items():
                            loader.download_storyitem(item, target=username)
                    return {'status': 'success', 'message': f'Stories downloaded for @{username}', 'title': f'Stories @{username}', 'path': path}
            elif any(x in url for x in ['/reel/', '/p/', '/tv/']):
                shortcode = self._extract_instagram_shortcode(url)
                post = instaloader.Post.from_shortcode(loader.context, shortcode)
                loader.download_post(post, target=post.owner_username)
                kind = 'reel' if post.is_video else 'post'
                caption = post.caption[:60] + '...' if post.caption and len(post.caption) > 60 else (post.caption or f'Instagram {kind}')
                return {'status': 'success', 'message': f'Instagram {kind} downloaded from @{post.owner_username}', 'title': caption, 'path': path}
            else:
                username = self._extract_instagram_username(url)
                profile = instaloader.Profile.from_username(loader.context, username)
                count = 0
                for post in profile.get_posts():
                    if count >= 10:
                        break
                    loader.download_post(post, target=username)
                    count += 1
                return {'status': 'success', 'message': f'Downloaded {count} recent posts from @{username}', 'title': f'Posts @{username}', 'path': path}
        except Exception:
            # Robust fallback to yt-dlp
            return self._generic_download(url, path, 'Instagram Video', 'Instagram_%(uploader)s_%(title)s.%(ext)s',
                                           progress_cb, is_audio=is_audio, cookies_path=cookies_path)

    def _generic_download(self, url: str, path: str, label: str, template: str,
                           progress_cb=None, is_audio: bool = False, audio_codec: str = 'mp3',
                           cookies_path=None):
        """Universal fallback download using yt-dlp."""
        fmt = 'bestaudio/best' if is_audio else 'bestvideo+bestaudio/best'
        opts = self._ydl_opts(path, template, fmt=fmt, is_audio=is_audio, audio_codec=audio_codec)
        if cookies_path and os.path.exists(cookies_path):
            opts['cookiefile'] = cookies_path
        if progress_cb:
            opts['progress_hooks'] = [progress_cb]

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            title = info.get('title', label) if info else label
            uploader = info.get('uploader', 'Unknown') if info else 'Unknown'
            return {
                'status': 'success',
                'message': f'Downloaded: {title}',
                'title': title,
                'uploader': uploader,
                'path': path,
                'type': 'audio' if is_audio else 'video'
            }

    def download_content(self, url: str, target_dir: str = None, progress_cb=None,
                         quality='Best Available', subtitles=False,
                         subtitle_language='English',
                         playback_mode='Best Quality (VLC recommended for 4K)',
                         cookies_path=None) -> dict:
        """Main entry point to download any URL."""
        url = url.strip()
        if not is_valid_url(url):
            return {'status': 'error', 'message': 'Only http/https URLs are supported'}

        base_folder = target_dir or DOWNLOAD_DIR
        plat = self.detect_platform(url)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        folder = os.path.join(base_folder, f'{plat}_{ts}')
        os.makedirs(folder, exist_ok=True)

        is_audio = 'Audio Only' in quality
        audio_codec = 'mp3' if 'MP3' in quality else ('m4a' if 'M4A' in quality else 'wav')

        try:
            if plat == 'youtube':
                res = self.download_youtube(
                    url, folder, progress_cb, quality, subtitles,
                    subtitle_language, playback_mode, cookies_path
                )
            elif plat == 'instagram':
                res = self.download_instagram(url, folder, progress_cb, cookies_path, quality)
            else:
                template_map = {
                    'tiktok':     'TikTok_%(uploader)s_%(title)s.%(ext)s',
                    'twitter':    'Twitter_%(uploader)s_%(title)s.%(ext)s',
                    'facebook':   'Facebook_%(title)s.%(ext)s',
                    'reddit':     'Reddit_%(title)s.%(ext)s',
                    'twitch':     'Twitch_%(title)s.%(ext)s',
                    'pinterest':  'Pinterest_%(title)s.%(ext)s',
                    'linkedin':   'LinkedIn_%(title)s.%(ext)s',
                    'snapchat':   'Snapchat_%(title)s.%(ext)s',
                    'vimeo':      'Vimeo_%(title)s.%(ext)s',
                    'dailymotion':'Dailymotion_%(title)s.%(ext)s',
                    'soundcloud': 'SoundCloud_%(uploader)s_%(title)s.%(ext)s',
                }
                tmpl = template_map.get(plat, '%(extractor)s_%(title)s.%(ext)s')
                label = self.PLATFORM_INFO.get(plat, {}).get('name', 'Media')
                res = self._generic_download(
                    url, folder, label, tmpl, progress_cb,
                    is_audio=is_audio, audio_codec=audio_codec, cookies_path=cookies_path
                )

            res['platform'] = plat
            res['destination_folder'] = folder
            return res

        except Exception as e:
            return {'status': 'error', 'message': str(e), 'platform': plat}


# ═══════════════════════════════════════════════════════════════════════════════
# Styling & Design Tokens
# ═══════════════════════════════════════════════════════════════════════════════

COLORS = {
    'bg_dark':        '#080808',
    'bg_card':        '#121212',
    'bg_elevated':    '#1A1A1A',
    'bg_input':       '#222222',
    'bg_hover':       '#2C2C2C',
    'accent':         '#F59E0B',      # amber-500
    'accent_hover':   '#D97706',      # amber-600
    'accent_glow':    '#452908',
    'accent_light':   '#FBBF24',
    'text_primary':   '#F5F5F5',
    'text_secondary': '#A3A3A3',
    'text_muted':     '#525252',
    'success':        '#22C55E',
    'success_bg':     '#062410',
    'error':          '#EF4444',
    'error_bg':       '#260C0C',
    'warning':        '#F59E0B',
    'border':         '#2A2A2A',
    'border_focus':   '#F59E0B',
}

if platform.system() == 'Darwin':
    FONT_FAMILY = 'SF Pro Display'
elif platform.system() == 'Windows':
    FONT_FAMILY = 'Segoe UI'
else:
    FONT_FAMILY = 'Ubuntu'


# ═══════════════════════════════════════════════════════════════════════════════
# Desktop GUI Application (CustomTkinter)
# ═══════════════════════════════════════════════════════════════════════════════

class AnyVideoApp(ctk.CTk):
    """Main Desktop Application Window."""

    WIDTH = 940
    HEIGHT = 680

    def __init__(self):
        super().__init__()

        self.title('AnyVideo — Universal Video & Audio Downloader')
        self.geometry(f'{self.WIDTH}x{self.HEIGHT}')
        self.minsize(820, 580)
        self.configure(fg_color=COLORS['bg_dark'])

        ctk.set_appearance_mode('dark')
        ctk.set_default_color_theme('dark-blue')

        # State & Engine
        self.settings = APP_SETTINGS
        self.downloader = UniversalDownloader()
        self._is_downloading = False
        self._last_download_result = None

        # Build Complete UI
        self._build_header()
        self._build_tabs()
        self._build_status_bar()

        # Check for updates in background
        if self.settings.get('auto_check_updates', True):
            self.after(2500, self._check_for_updates)

    # ──────────────────────────────────────────────────────────────────────────
    # Header Bar
    # ──────────────────────────────────────────────────────────────────────────
    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color=COLORS['bg_card'], corner_radius=0, height=72)
        header.pack(fill='x')
        header.pack_propagate(False)

        # Brand / Title
        brand_frame = ctk.CTkFrame(header, fg_color='transparent')
        brand_frame.pack(side='left', padx=24, pady=14)

        logo_title = ctk.CTkLabel(
            brand_frame, text='⬇ AnyVideo',
            font=ctk.CTkFont(family=FONT_FAMILY, size=22, weight='bold'),
            text_color=COLORS['accent'],
        )
        logo_title.pack(side='left')

        version_badge = ctk.CTkLabel(
            brand_frame, text=f' v{APP_VERSION} ',
            font=ctk.CTkFont(family=FONT_FAMILY, size=10, weight='bold'),
            text_color=COLORS['accent_light'],
            fg_color=COLORS['accent_glow'],
            corner_radius=6, height=20,
        )
        version_badge.pack(side='left', padx=(8, 12))

        subtitle = ctk.CTkLabel(
            brand_frame, text='Universal Video & Audio Downloader',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=COLORS['text_muted'],
        )
        subtitle.pack(side='left')

        # Header Right Actions
        right_actions = ctk.CTkFrame(header, fg_color='transparent')
        right_actions.pack(side='right', padx=20, pady=16)

        open_folder_btn = ctk.CTkButton(
            right_actions, text='📂 Open Folder',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_secondary'], width=130, height=36, corner_radius=8,
            command=self._open_downloads_folder,
        )
        open_folder_btn.pack(side='right', padx=(8, 0))

    # ──────────────────────────────────────────────────────────────────────────
    # Tabs System
    # ──────────────────────────────────────────────────────────────────────────
    def _build_tabs(self):
        self.tabview = ctk.CTkTabview(
            self,
            fg_color=COLORS['bg_dark'],
            segmented_button_fg_color=COLORS['bg_card'],
            segmented_button_selected_color=COLORS['accent'],
            segmented_button_selected_hover_color=COLORS['accent_hover'],
            segmented_button_unselected_color=COLORS['bg_card'],
            segmented_button_unselected_hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_primary'],
            corner_radius=12,
        )
        self.tabview.pack(fill='both', expand=True, padx=20, pady=(6, 4))

        # Add tabs
        tab_single = self.tabview.add('  ⬇  Single Download  ')
        tab_bulk   = self.tabview.add('  📋  Bulk Download  ')
        tab_files  = self.tabview.add('  📁  Downloads Manager  ')
        tab_config = self.tabview.add('  ⚙  Settings  ')

        self._build_single_tab(tab_single)
        self._build_bulk_tab(tab_bulk)
        self._build_files_tab(tab_files)
        self._build_settings_tab(tab_config)

    # ──────────────────────────────────────────────────────────────────────────
    # Tab 1: Single Download
    # ──────────────────────────────────────────────────────────────────────────
    def _build_single_tab(self, parent):
        scroll = ctk.CTkScrollableFrame(parent, fg_color='transparent')
        scroll.pack(fill='both', expand=True, padx=8, pady=8)

        card = ctk.CTkFrame(scroll, fg_color=COLORS['bg_card'], corner_radius=16, border_width=1, border_color=COLORS['border'])
        card.pack(fill='x', pady=(6, 12))

        inner = ctk.CTkFrame(card, fg_color='transparent')
        inner.pack(fill='x', padx=26, pady=24)

        # Instruction row with Platform badge
        header_row = ctk.CTkFrame(inner, fg_color='transparent')
        header_row.pack(fill='x', pady=(0, 10))

        ctk.CTkLabel(
            header_row, text='Paste video or audio URL',
            font=ctk.CTkFont(family=FONT_FAMILY, size=15, weight='bold'),
            text_color=COLORS['text_primary'],
        ).pack(side='left')

        self.platform_badge = ctk.CTkLabel(
            header_row, text='',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            text_color=COLORS['accent_light'],
            fg_color=COLORS['accent_glow'],
            corner_radius=8, height=28, padx=10,
        )
        # Initially hidden

        # URL Input with Paste & Clear Buttons
        input_row = ctk.CTkFrame(inner, fg_color='transparent')
        input_row.pack(fill='x', pady=(0, 14))

        self.url_entry = ctk.CTkEntry(
            input_row,
            placeholder_text='https://www.youtube.com/watch?v=... or Instagram, TikTok, Twitter/X, etc.',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            fg_color=COLORS['bg_input'],
            border_color=COLORS['border'],
            text_color=COLORS['text_primary'],
            placeholder_text_color=COLORS['text_muted'],
            height=44, corner_radius=10,
        )
        self.url_entry.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.url_entry.bind('<KeyRelease>', self._on_url_change)
        self.url_entry.bind('<Return>', lambda e: self._start_single_download())

        # Paste Clipboard Button
        paste_btn = ctk.CTkButton(
            input_row, text='📋 Paste',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_primary'], width=80, height=44, corner_radius=10,
            command=self._paste_clipboard,
        )
        paste_btn.pack(side='left', padx=(0, 8))

        # Clear Button
        clear_btn = ctk.CTkButton(
            input_row, text='✖ Clear',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_muted'], width=75, height=44, corner_radius=10,
            command=self._clear_url_entry,
        )
        clear_btn.pack(side='left', padx=(0, 8))

        # Download Action Button
        self.download_btn = ctk.CTkButton(
            input_row, text='⬇  Download',
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight='bold'),
            fg_color=COLORS['accent'], hover_color=COLORS['accent_hover'],
            text_color='#000000', width=140, height=44, corner_radius=10,
            command=self._start_single_download,
        )
        self.download_btn.pack(side='right')

        # ── Options Bar (Quality, Audio Only, Playback, Subtitles) ─────────────
        options_box = ctk.CTkFrame(inner, fg_color=COLORS['bg_elevated'], corner_radius=12)
        options_box.pack(fill='x', pady=(4, 0))

        opt_grid = ctk.CTkFrame(options_box, fg_color='transparent')
        opt_grid.pack(fill='x', padx=16, pady=12)

        # Row 1: Quality / Format Selector
        r1 = ctk.CTkFrame(opt_grid, fg_color='transparent')
        r1.pack(fill='x', pady=4)

        ctk.CTkLabel(
            r1, text='Format / Quality:',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            text_color=COLORS['text_secondary'], width=120, anchor='w',
        ).pack(side='left')

        self.quality_var = ctk.StringVar(value=self.settings.get('default_quality', 'Best Available'))
        self.quality_menu = ctk.CTkOptionMenu(
            r1,
            values=[
                'Best Available',
                '4K (2160p)',
                '1440p (2K)',
                '1080p (Full HD)',
                '720p (HD)',
                '480p',
                '360p',
                'Audio Only (MP3)',
                'Audio Only (M4A)',
                'Audio Only (WAV)',
            ],
            variable=self.quality_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_input'], button_color=COLORS['accent'],
            button_hover_color=COLORS['accent_hover'], text_color=COLORS['text_primary'],
            dropdown_fg_color=COLORS['bg_card'], dropdown_hover_color=COLORS['bg_hover'],
            dropdown_text_color=COLORS['text_primary'], width=200,
        )
        self.quality_menu.pack(side='left', padx=(6, 16))

        # Playback Compatibility
        ctk.CTkLabel(
            r1, text='Compatibility:',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            text_color=COLORS['text_secondary'], width=100, anchor='w',
        ).pack(side='left')

        self.playback_var = ctk.StringVar(value=self.settings.get('playback_mode', 'Best Quality (VLC recommended for 4K)'))
        ctk.CTkOptionMenu(
            r1,
            values=['Best Quality (VLC recommended for 4K)', 'Windows Media Player (H.264 + AAC)'],
            variable=self.playback_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_input'], button_color=COLORS['accent'],
            button_hover_color=COLORS['accent_hover'], text_color=COLORS['text_primary'],
            dropdown_fg_color=COLORS['bg_card'], dropdown_hover_color=COLORS['bg_hover'],
            dropdown_text_color=COLORS['text_primary'], width=250,
        ).pack(side='left', padx=(6, 0))

        # Row 2: Subtitles & Languages
        r2 = ctk.CTkFrame(opt_grid, fg_color='transparent')
        r2.pack(fill='x', pady=(8, 0))

        self.subtitles_var = ctk.BooleanVar(value=self.settings.get('download_subtitles', False))
        ctk.CTkCheckBox(
            r2, text='Download Subtitles',
            variable=self.subtitles_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            text_color=COLORS['text_secondary'],
            fg_color=COLORS['accent'], hover_color=COLORS['accent_hover'],
            checkmark_color='#000000', border_color=COLORS['border'],
        ).pack(side='left', padx=(0, 16))

        ctk.CTkLabel(
            r2, text='Language:',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=COLORS['text_secondary'],
        ).pack(side='left', padx=(0, 6))

        self.subtitle_language_var = ctk.StringVar(value=self.settings.get('subtitle_language', 'English'))
        ctk.CTkOptionMenu(
            r2,
            values=['English', 'Hindi', 'Spanish', 'French', 'German', 'Japanese', 'Korean', 'Portuguese', 'Russian', 'Arabic', 'All available'],
            variable=self.subtitle_language_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_input'], button_color=COLORS['accent'],
            button_hover_color=COLORS['accent_hover'], text_color=COLORS['text_primary'],
            dropdown_fg_color=COLORS['bg_card'], dropdown_hover_color=COLORS['bg_hover'],
            dropdown_text_color=COLORS['text_primary'], width=140,
        ).pack(side='left')

        # ── Live Progress Card (Hidden initially) ─────────────────────────────
        self.progress_frame = ctk.CTkFrame(inner, fg_color=COLORS['bg_elevated'], corner_radius=12)
        # Initially hidden

        p_inner = ctk.CTkFrame(self.progress_frame, fg_color='transparent')
        p_inner.pack(fill='x', padx=16, pady=12)

        p_top = ctk.CTkFrame(p_inner, fg_color='transparent')
        p_top.pack(fill='x', pady=(0, 6))

        self.progress_status_label = ctk.CTkLabel(
            p_top, text='⏳ Downloading...',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['accent_light'],
        )
        self.progress_status_label.pack(side='left')

        self.progress_pct_label = ctk.CTkLabel(
            p_top, text='0%',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['accent_light'],
        )
        self.progress_pct_label.pack(side='right')

        self.progress_bar = ctk.CTkProgressBar(
            p_inner,
            fg_color=COLORS['bg_input'], progress_color=COLORS['accent'],
            height=10, corner_radius=5, mode='determinate',
        )
        self.progress_bar.set(0)
        self.progress_bar.pack(fill='x')

        p_bottom = ctk.CTkFrame(p_inner, fg_color='transparent')
        p_bottom.pack(fill='x', pady=(6, 0))

        self.progress_speed_label = ctk.CTkLabel(
            p_bottom, text='',
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=COLORS['text_muted'],
        )
        self.progress_speed_label.pack(side='left')

        self.progress_eta_label = ctk.CTkLabel(
            p_bottom, text='',
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=COLORS['text_muted'],
        )
        self.progress_eta_label.pack(side='right')

        # ── Result & Success Action Card ──────────────────────────────────────
        self.result_card = ctk.CTkFrame(inner, fg_color=COLORS['bg_elevated'], corner_radius=12)
        # Initially hidden

        self.result_inner = ctk.CTkFrame(self.result_card, fg_color='transparent')
        self.result_inner.pack(fill='x', padx=16, pady=12)

        self.result_title = ctk.CTkLabel(
            self.result_inner, text='',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['success'], wraplength=640, justify='left',
        )
        self.result_title.pack(anchor='w', pady=(0, 6))

        self.result_actions_row = ctk.CTkFrame(self.result_inner, fg_color='transparent')
        self.result_actions_row.pack(fill='x', pady=(4, 0))

        self.play_btn = ctk.CTkButton(
            self.result_actions_row, text='▶  Play / Open',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            fg_color=COLORS['success'], hover_color='#16A34A',
            text_color='#000000', width=120, height=32, corner_radius=6,
            command=self._play_last_download,
        )
        self.play_btn.pack(side='left', padx=(0, 8))

        self.show_folder_btn = ctk.CTkButton(
            self.result_actions_row, text='📂  Show in Folder',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_input'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_primary'], width=130, height=32, corner_radius=6,
            command=self._show_last_download_folder,
        )
        self.show_folder_btn.pack(side='left')

        # ── Supported Platforms Showcase ──────────────────────────────────────
        showcase_card = ctk.CTkFrame(scroll, fg_color=COLORS['bg_card'], corner_radius=16, border_width=1, border_color=COLORS['border'])
        showcase_card.pack(fill='x', pady=(0, 10))

        sc_inner = ctk.CTkFrame(showcase_card, fg_color='transparent')
        sc_inner.pack(fill='x', padx=26, pady=20)

        ctk.CTkLabel(
            sc_inner, text='Supported Platforms & Features',
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight='bold'),
            text_color=COLORS['text_primary'],
        ).pack(anchor='w', pady=(0, 10))

        badges_grid = ctk.CTkFrame(sc_inner, fg_color='transparent')
        badges_grid.pack(fill='x')

        showcase_items = [
            ('▶  YouTube', '#FF0000', '4K / HD / Shorts / Playlists / MP3'),
            ('📷  Instagram', '#E1306C', 'Reels / Posts / Stories / Carousels'),
            ('🎵  TikTok', '#00F2EA', 'HD Videos / Sounds / Slideshows'),
            ('🐦  Twitter / X', '#1DA1F2', 'Videos / GIFs / Threads'),
            ('📘  Facebook', '#1877F2', 'Watch / Reels / HD Videos'),
            ('🤖  Reddit', '#FF4500', 'Videos with synced audio'),
            ('🎮  Twitch', '#9146FF', 'Clips / Highlights / VODs'),
            ('📌  Pinterest', '#E60023', 'Idea Pins / Videos'),
            ('💼  LinkedIn', '#0A66C2', 'Video Posts / Presentations'),
            ('📺  Vimeo', '#1AB7EA', 'High quality streaming videos'),
            ('🎧  SoundCloud', '#FF5500', 'HQ Audio & Tracks'),
            ('🌐  Universal Web', '#F59E0B', '1000+ online video websites'),
        ]

        for i, (label, color, desc) in enumerate(showcase_items):
            box = ctk.CTkFrame(badges_grid, fg_color=COLORS['bg_elevated'], corner_radius=8, height=44)
            box.grid(row=i // 3, column=i % 3, padx=4, pady=4, sticky='ew')
            box.pack_propagate(False)

            ctk.CTkLabel(
                box, text=f'  {label}  ',
                font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
                text_color=color,
            ).pack(side='left', padx=(6, 2))

            ctk.CTkLabel(
                box, text=desc,
                font=ctk.CTkFont(family=FONT_FAMILY, size=10),
                text_color=COLORS['text_muted'],
            ).pack(side='left', padx=2)

        for c in range(3):
            badges_grid.columnconfigure(c, weight=1)

    # ──────────────────────────────────────────────────────────────────────────
    # Tab 2: Bulk Download
    # ──────────────────────────────────────────────────────────────────────────
    def _build_bulk_tab(self, parent):
        wrapper = ctk.CTkFrame(parent, fg_color='transparent')
        wrapper.pack(fill='both', expand=True, padx=8, pady=8)

        card = ctk.CTkFrame(wrapper, fg_color=COLORS['bg_card'], corner_radius=16, border_width=1, border_color=COLORS['border'])
        card.pack(fill='both', expand=True)

        inner = ctk.CTkFrame(card, fg_color='transparent')
        inner.pack(fill='both', expand=True, padx=26, pady=24)

        # Header with actions
        top_row = ctk.CTkFrame(inner, fg_color='transparent')
        top_row.pack(fill='x', pady=(0, 10))

        ctk.CTkLabel(
            top_row, text='Batch Download Multiple URLs (one per line)',
            font=ctk.CTkFont(family=FONT_FAMILY, size=15, weight='bold'),
            text_color=COLORS['text_primary'],
        ).pack(side='left')

        # Paste & Import buttons
        ctk.CTkButton(
            top_row, text='📁 Import .txt',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_secondary'], width=100, height=32, corner_radius=6,
            command=self._bulk_import_file,
        ).pack(side='right', padx=(6, 0))

        ctk.CTkButton(
            top_row, text='📋 Paste Clipboard',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_secondary'], width=130, height=32, corner_radius=6,
            command=self._bulk_paste_clipboard,
        ).pack(side='right', padx=(6, 0))

        ctk.CTkButton(
            top_row, text='✖ Clear',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_muted'], width=70, height=32, corner_radius=6,
            command=self._bulk_clear,
        ).pack(side='right')

        # Text Area
        self.bulk_text = ctk.CTkTextbox(
            inner,
            font=ctk.CTkFont(family='Consolas', size=13),
            fg_color=COLORS['bg_input'], text_color=COLORS['text_primary'],
            border_color=COLORS['border'], border_width=1, corner_radius=10,
        )
        self.bulk_text.pack(fill='both', expand=True, pady=(0, 12))
        self.bulk_text.bind('<KeyRelease>', self._on_bulk_text_change)

        # Bottom control row
        bottom_row = ctk.CTkFrame(inner, fg_color='transparent')
        bottom_row.pack(fill='x')

        self.bulk_counter = ctk.CTkLabel(
            bottom_row, text='0 URLs detected',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['text_muted'],
        )
        self.bulk_counter.pack(side='left')

        self.bulk_progress_label = ctk.CTkLabel(
            bottom_row, text='',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['accent_light'],
        )
        self.bulk_progress_label.pack(side='left', padx=20)

        self.bulk_btn = ctk.CTkButton(
            bottom_row, text='⬇  Download All',
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight='bold'),
            fg_color=COLORS['accent'], hover_color=COLORS['accent_hover'],
            text_color='#000000', width=160, height=42, corner_radius=10,
            command=self._start_bulk_download,
        )
        self.bulk_btn.pack(side='right')

    # ──────────────────────────────────────────────────────────────────────────
    # Tab 3: Downloads Manager
    # ──────────────────────────────────────────────────────────────────────────
    def _build_files_tab(self, parent):
        wrapper = ctk.CTkFrame(parent, fg_color='transparent')
        wrapper.pack(fill='both', expand=True, padx=8, pady=8)

        # Toolbar
        toolbar = ctk.CTkFrame(wrapper, fg_color='transparent')
        toolbar.pack(fill='x', pady=(4, 10))

        ctk.CTkLabel(
            toolbar, text='Downloaded Media Library',
            font=ctk.CTkFont(family=FONT_FAMILY, size=16, weight='bold'),
            text_color=COLORS['text_primary'],
        ).pack(side='left', padx=(0, 16))

        # Search Bar
        self.file_search_entry = ctk.CTkEntry(
            toolbar, placeholder_text='🔍 Search downloaded files...',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_input'], border_color=COLORS['border'],
            text_color=COLORS['text_primary'], placeholder_text_color=COLORS['text_muted'],
            height=36, corner_radius=8, width=240,
        )
        self.file_search_entry.pack(side='left', fill='x', expand=True, padx=(0, 12))
        self.file_search_entry.bind('<KeyRelease>', lambda e: self._refresh_files())

        # Buttons
        ctk.CTkButton(
            toolbar, text='🔄 Refresh',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_card'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_secondary'], width=95, height=36, corner_radius=8,
            command=self._refresh_files,
        ).pack(side='right', padx=(6, 0))

        ctk.CTkButton(
            toolbar, text='📂 Open Folder',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_card'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_secondary'], width=120, height=36, corner_radius=8,
            command=self._open_downloads_folder,
        ).pack(side='right', padx=(6, 0))

        ctk.CTkButton(
            toolbar, text='🗑 Clear All',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_card'], hover_color='#7F1D1D',
            text_color=COLORS['error'], width=95, height=36, corner_radius=8,
            command=self._clear_downloads,
        ).pack(side='right')

        # Scrollable file list
        self.files_scroll = ctk.CTkScrollableFrame(
            wrapper,
            fg_color=COLORS['bg_card'],
            corner_radius=12,
            scrollbar_button_color=COLORS['bg_hover'],
            scrollbar_button_hover_color=COLORS['text_muted'],
        )
        self.files_scroll.pack(fill='both', expand=True)

        self._refresh_files()

    # ──────────────────────────────────────────────────────────────────────────
    # Tab 4: Settings & Configuration
    # ──────────────────────────────────────────────────────────────────────────
    def _build_settings_tab(self, parent):
        scroll = ctk.CTkScrollableFrame(parent, fg_color='transparent')
        scroll.pack(fill='both', expand=True, padx=8, pady=8)

        card = ctk.CTkFrame(scroll, fg_color=COLORS['bg_card'], corner_radius=16, border_width=1, border_color=COLORS['border'])
        card.pack(fill='x', pady=6)

        inner = ctk.CTkFrame(card, fg_color='transparent')
        inner.pack(fill='x', padx=28, pady=24)

        ctk.CTkLabel(
            inner, text='Application Preferences & Settings',
            font=ctk.CTkFont(family=FONT_FAMILY, size=16, weight='bold'),
            text_color=COLORS['text_primary'],
        ).pack(anchor='w', pady=(0, 16))

        # ── 1. Download Location
        ctk.CTkLabel(
            inner, text='Download Folder Location:',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['text_secondary'],
        ).pack(anchor='w', pady=(0, 4))

        loc_row = ctk.CTkFrame(inner, fg_color='transparent')
        loc_row.pack(fill='x', pady=(0, 16))

        self.setting_dir_entry = ctk.CTkEntry(
            loc_row,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_input'], border_color=COLORS['border'],
            text_color=COLORS['text_primary'], height=38, corner_radius=8,
        )
        self.setting_dir_entry.insert(0, self.settings.get('download_dir', DEFAULT_DOWNLOAD_DIR))
        self.setting_dir_entry.pack(side='left', fill='x', expand=True, padx=(0, 8))

        ctk.CTkButton(
            loc_row, text='Browse...',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight='bold'),
            fg_color=COLORS['accent'], hover_color=COLORS['accent_hover'],
            text_color='#000000', width=100, height=38, corner_radius=8,
            command=self._browse_download_folder,
        ).pack(side='left', padx=(0, 6))

        ctk.CTkButton(
            loc_row, text='Reset',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_muted'], width=75, height=38, corner_radius=8,
            command=self._reset_download_folder,
        ).pack(side='left')

        # ── 2. Cookies File for YouTube / Instagram Private Content
        ctk.CTkLabel(
            inner, text='Cookies File (cookies.txt) — Optional:',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['text_secondary'],
        ).pack(anchor='w', pady=(0, 2))

        ctk.CTkLabel(
            inner, text='Used to bypass YouTube bot checks or download age-restricted/member videos.',
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=COLORS['text_muted'],
        ).pack(anchor='w', pady=(0, 6))

        cookie_row = ctk.CTkFrame(inner, fg_color='transparent')
        cookie_row.pack(fill='x', pady=(0, 16))

        self.setting_cookie_entry = ctk.CTkEntry(
            cookie_row,
            placeholder_text='No cookies.txt selected (optional)',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_input'], border_color=COLORS['border'],
            text_color=COLORS['text_primary'], placeholder_text_color=COLORS['text_muted'],
            height=38, corner_radius=8,
        )
        self.setting_cookie_entry.insert(0, self.settings.get('cookies_path', ''))
        self.setting_cookie_entry.pack(side='left', fill='x', expand=True, padx=(0, 8))

        ctk.CTkButton(
            cookie_row, text='Browse...',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_primary'], width=100, height=38, corner_radius=8,
            command=self._browse_cookie_file,
        ).pack(side='left', padx=(0, 6))

        ctk.CTkButton(
            cookie_row, text='Clear',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_muted'], width=75, height=38, corner_radius=8,
            command=lambda: self.setting_cookie_entry.delete(0, 'end'),
        ).pack(side='left')

        # ── 3. FFmpeg Engine Status
        ctk.CTkLabel(
            inner, text='Media Processing Engine (FFmpeg):',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['text_secondary'],
        ).pack(anchor='w', pady=(0, 4))

        if FFMPEG_PATH:
            ffmpeg_status = f'✓ FFmpeg detected at: {FFMPEG_PATH}'
            ffmpeg_color = COLORS['success']
        else:
            ffmpeg_status = '⚠ FFmpeg was not detected. Installing FFmpeg is recommended for 4K video merging & MP3 audio extraction.'
            ffmpeg_color = COLORS['error']

        ctk.CTkLabel(
            inner, text=ffmpeg_status,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=ffmpeg_color, wraplength=700, justify='left',
        ).pack(anchor='w', pady=(0, 16))

        # ── 4. Updates & Maintenance
        ctk.CTkLabel(
            inner, text='Updates & Diagnostics:',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            text_color=COLORS['text_secondary'],
        ).pack(anchor='w', pady=(0, 4))

        upd_row = ctk.CTkFrame(inner, fg_color='transparent')
        upd_row.pack(fill='x', pady=(0, 20))

        ctk.CTkLabel(
            upd_row, text=f'Current Version: v{APP_VERSION}',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=COLORS['text_muted'],
        ).pack(side='left', padx=(0, 16))

        ctk.CTkButton(
            upd_row, text='🔄 Check for Updates Now',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_primary'], width=180, height=36, corner_radius=8,
            command=self._manual_check_updates,
        ).pack(side='left')

        # ── 5. Save Button
        save_btn = ctk.CTkButton(
            inner, text='💾  Save All Settings',
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight='bold'),
            fg_color=COLORS['accent'], hover_color=COLORS['accent_hover'],
            text_color='#000000', width=200, height=44, corner_radius=10,
            command=self._save_settings,
        )
        save_btn.pack(anchor='w')

    # ──────────────────────────────────────────────────────────────────────────
    # Status Bar
    # ──────────────────────────────────────────────────────────────────────────
    def _build_status_bar(self):
        bar = ctk.CTkFrame(self, fg_color=COLORS['bg_card'], corner_radius=0, height=34)
        bar.pack(fill='x', side='bottom')
        bar.pack_propagate(False)

        self.status_label = ctk.CTkLabel(
            bar, text='Ready',
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=COLORS['text_muted'],
        )
        self.status_label.pack(side='left', padx=18)

        self.path_status_label = ctk.CTkLabel(
            bar, text=f'📁 {DOWNLOAD_DIR}',
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=COLORS['text_muted'],
        )
        self.path_status_label.pack(side='right', padx=18)

    # ──────────────────────────────────────────────────────────────────────────
    # Event Handlers & Helper Actions
    # ──────────────────────────────────────────────────────────────────────────
    def _on_url_change(self, event=None):
        url = self.url_entry.get().strip()
        if url:
            plat = self.downloader.detect_platform(url)
            info = UniversalDownloader.PLATFORM_INFO.get(plat, UniversalDownloader.PLATFORM_INFO['unknown'])
            self.platform_badge.configure(text=f'  {info["badge"]}  ', text_color=info['color'])
            self.platform_badge.pack(side='right')
        else:
            self.platform_badge.pack_forget()

    def _paste_clipboard(self):
        try:
            clipboard = self.clipboard_get().strip()
            if clipboard:
                self.url_entry.delete(0, 'end')
                self.url_entry.insert(0, clipboard)
                self._on_url_change()
        except Exception:
            pass

    def _clear_url_entry(self):
        self.url_entry.delete(0, 'end')
        self._on_url_change()
        self.result_card.pack_forget()

    def _on_bulk_text_change(self, event=None):
        text = self.bulk_text.get('1.0', 'end').strip()
        urls = [u.strip() for u in text.splitlines() if u.strip()]
        self.bulk_counter.configure(text=f'{len(urls)} URL{"s" if len(urls) != 1 else ""} detected')

    def _bulk_paste_clipboard(self):
        try:
            clipboard = self.clipboard_get().strip()
            if clipboard:
                current = self.bulk_text.get('1.0', 'end').strip()
                new_text = f'{current}\n{clipboard}' if current else clipboard
                self.bulk_text.delete('1.0', 'end')
                self.bulk_text.insert('1.0', new_text)
                self._on_bulk_text_change()
        except Exception:
            pass

    def _bulk_clear(self):
        self.bulk_text.delete('1.0', 'end')
        self._on_bulk_text_change()
        self.bulk_progress_label.configure(text='')

    def _bulk_import_file(self):
        file_path = filedialog.askopenfilename(
            title='Import URLs from text file',
            filetypes=[('Text Files', '*.txt'), ('All Files', '*.*')]
        )
        if file_path and os.path.isfile(file_path):
            try:
                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()
                current = self.bulk_text.get('1.0', 'end').strip()
                new_text = f'{current}\n{content}' if current else content
                self.bulk_text.delete('1.0', 'end')
                self.bulk_text.insert('1.0', new_text)
                self._on_bulk_text_change()
            except Exception as e:
                messagebox.showerror('Error', f'Failed to read file: {e}')

    def _browse_download_folder(self):
        folder = filedialog.askdirectory(title='Select Download Directory')
        if folder:
            self.setting_dir_entry.delete(0, 'end')
            self.setting_dir_entry.insert(0, folder)

    def _reset_download_folder(self):
        self.setting_dir_entry.delete(0, 'end')
        self.setting_dir_entry.insert(0, DEFAULT_DOWNLOAD_DIR)

    def _browse_cookie_file(self):
        cookie = filedialog.askopenfilename(
            title='Select cookies.txt file',
            filetypes=[('Text Files', '*.txt'), ('All Files', '*.*')]
        )
        if cookie:
            self.setting_cookie_entry.delete(0, 'end')
            self.setting_cookie_entry.insert(0, cookie)

    def _save_settings(self):
        new_dir = self.setting_dir_entry.get().strip() or DEFAULT_DOWNLOAD_DIR
        cookie = self.setting_cookie_entry.get().strip()

        os.makedirs(new_dir, exist_ok=True)

        global DOWNLOAD_DIR
        DOWNLOAD_DIR = new_dir
        self.settings['download_dir'] = new_dir
        self.settings['cookies_path'] = cookie
        self.settings['default_quality'] = self.quality_var.get()
        self.settings['playback_mode'] = self.playback_var.get()
        self.settings['download_subtitles'] = self.subtitles_var.get()
        self.settings['subtitle_language'] = self.subtitle_language_var.get()

        SettingsManager.save(self.settings)
        self.path_status_label.configure(text=f'📁 {DOWNLOAD_DIR}')
        self._set_status('✓ Settings saved successfully!', COLORS['success'])
        messagebox.showinfo('Settings Saved', 'Your preferences have been saved!')

    # ──────────────────────────────────────────────────────────────────────────
    # Download Progress Hook
    # ──────────────────────────────────────────────────────────────────────────
    def _progress_hook(self, d):
        status = d.get('status')
        if status == 'downloading':
            pct_str = d.get('_percent_str', '').strip()
            speed = d.get('_speed_str', '').strip()
            eta = d.get('_eta_str', '').strip()

            clean_pct = re.sub(r'\x1b\[[0-9;]*m', '', pct_str).replace('%', '').strip()
            try:
                pct_val = float(clean_pct) / 100.0
                self.after(0, lambda p=pct_val: self.progress_bar.set(p))
            except Exception:
                pass

            self.after(0, lambda: self.progress_status_label.configure(text='⏳ Downloading media...'))
            self.after(0, lambda: self.progress_pct_label.configure(text=pct_str or '...'))
            self.after(0, lambda: self.progress_speed_label.configure(text=f'⚡ Speed: {speed}' if speed else ''))
            self.after(0, lambda: self.progress_eta_label.configure(text=f'⏱ ETA: {eta}' if eta else ''))
            self.after(0, lambda: self._set_status(f'Downloading… {pct_str} ({speed})', COLORS['accent']))

        elif status == 'finished':
            self.after(0, lambda: self.progress_status_label.configure(text='⚡ Merging & finalizing media...'))
            self.after(0, lambda: self.progress_bar.set(1.0))
            self.after(0, lambda: self.progress_pct_label.configure(text='100%'))
            self.after(0, lambda: self._set_status('Processing & merging streams…', COLORS['accent']))

    # ──────────────────────────────────────────────────────────────────────────
    # Single Download Execution
    # ──────────────────────────────────────────────────────────────────────────
    def _set_downloading(self, state: bool):
        self._is_downloading = state
        btn_state = 'disabled' if state else 'normal'
        self.download_btn.configure(state=btn_state)
        self.bulk_btn.configure(state=btn_state)

        if state:
            self.progress_frame.pack(fill='x', pady=(14, 0))
            self.progress_bar.set(0)
            self.progress_status_label.configure(text='Initializing download...')
            self.progress_pct_label.configure(text='0%')
            self.progress_speed_label.configure(text='')
            self.progress_eta_label.configure(text='')
            self.result_card.pack_forget()
        else:
            self.progress_frame.pack_forget()

    def _set_status(self, text: str, color: str = COLORS['text_muted']):
        self.status_label.configure(text=text, text_color=color)

    def _start_single_download(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning('URL Required', 'Please paste a valid video or audio URL.')
            return
        if self._is_downloading:
            return

        quality = self.quality_var.get()
        subtitles = self.subtitles_var.get()
        subtitle_language = self.subtitle_language_var.get()
        playback_mode = self.playback_var.get()
        cookies_path = self.settings.get('cookies_path', '')

        self._set_downloading(True)
        self._set_status('Starting download…', COLORS['accent'])

        def worker():
            try:
                result = self.downloader.download_content(
                    url, target_dir=DOWNLOAD_DIR, progress_cb=self._progress_hook,
                    quality=quality, subtitles=subtitles,
                    subtitle_language=subtitle_language, playback_mode=playback_mode,
                    cookies_path=cookies_path,
                )
                is_err = result.get('status') != 'success'
                msg = result.get('message', 'Download complete')

                if is_err:
                    self.after(0, lambda: self._show_error_result(msg))
                    self.after(0, lambda: self._set_status('Download failed', COLORS['error']))
                else:
                    self._last_download_result = result
                    self.after(0, lambda: self._show_success_result(result))
                    self.after(0, lambda: self._set_status('Download complete ✓', COLORS['success']))

            except Exception as e:
                self.after(0, lambda: self._show_error_result(f'Unexpected error: {str(e)}'))
                self.after(0, lambda: self._set_status('Error', COLORS['error']))
            finally:
                self.after(0, lambda: self._set_downloading(False))
                self.after(0, self._refresh_files)

        threading.Thread(target=worker, daemon=True).start()

    def _show_success_result(self, res):
        title = res.get('title', 'Media Item')
        msg = res.get('message', 'Downloaded successfully')
        self.result_title.configure(text=f'✓ {msg}', text_color=COLORS['success'])
        self.result_card.pack(fill='x', pady=(14, 0))

    def _show_error_result(self, err_msg):
        self.result_title.configure(text=f'✗ {err_msg}', text_color=COLORS['error'])
        self.result_card.pack(fill='x', pady=(14, 0))

    def _play_last_download(self):
        if not self._last_download_result:
            return
        folder = self._last_download_result.get('destination_folder') or self._last_download_result.get('path')
        if folder and os.path.exists(folder):
            files = [os.path.join(folder, f) for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f))]
            media_files = [f for f in files if f.lower().endswith(('.mp4', '.mkv', '.webm', '.mp3', '.m4a', '.wav'))]
            target = media_files[0] if media_files else (files[0] if files else folder)
            self._open_path(target)

    def _show_last_download_folder(self):
        if not self._last_download_result:
            return
        folder = self._last_download_result.get('destination_folder') or self._last_download_result.get('path')
        if folder and os.path.exists(folder):
            self._open_path(folder)

    # ──────────────────────────────────────────────────────────────────────────
    # Bulk Download Execution
    # ──────────────────────────────────────────────────────────────────────────
    def _start_bulk_download(self):
        text = self.bulk_text.get('1.0', 'end').strip()
        urls = [u.strip() for u in text.splitlines() if u.strip()]

        if not urls:
            self.bulk_progress_label.configure(text='No URLs entered.', text_color=COLORS['error'])
            return
        if len(urls) > MAX_BULK_URLS:
            self.bulk_progress_label.configure(
                text=f'Too many URLs — max {MAX_BULK_URLS} per batch.', text_color=COLORS['error'])
            return
        if self._is_downloading:
            return

        quality = self.quality_var.get()
        subtitles = self.subtitles_var.get()
        subtitle_language = self.subtitle_language_var.get()
        playback_mode = self.playback_var.get()
        cookies_path = self.settings.get('cookies_path', '')

        self._set_downloading(True)
        self._set_status('Bulk download starting…', COLORS['accent'])

        def worker():
            total = len(urls)
            success = 0

            for i, url in enumerate(urls, 1):
                self.after(0, lambda i=i, t=total: self.bulk_progress_label.configure(
                    text=f'Processing {i}/{t}…', text_color=COLORS['accent']))
                self.after(0, lambda i=i, t=total: self._set_status(
                    f'Bulk download: {i}/{t}', COLORS['accent']))

                try:
                    r = self.downloader.download_content(
                        url, target_dir=DOWNLOAD_DIR, progress_cb=self._progress_hook,
                        quality=quality, subtitles=subtitles,
                        subtitle_language=subtitle_language, playback_mode=playback_mode,
                        cookies_path=cookies_path,
                    )
                    if r.get('status') == 'success':
                        success += 1
                except Exception:
                    pass

            summary_text = f'✓ Done: {success}/{total} downloads succeeded'
            self.after(0, lambda: self.bulk_progress_label.configure(
                text=summary_text, text_color=COLORS['success']))
            self.after(0, lambda: self._set_status(summary_text, COLORS['success']))
            self.after(0, lambda: self._set_downloading(False))
            self.after(0, self._refresh_files)

        threading.Thread(target=worker, daemon=True).start()

    # ──────────────────────────────────────────────────────────────────────────
    # Downloads Library Manager
    # ──────────────────────────────────────────────────────────────────────────
    def _refresh_files(self):
        for widget in self.files_scroll.winfo_children():
            widget.destroy()

        if not os.path.exists(DOWNLOAD_DIR):
            os.makedirs(DOWNLOAD_DIR, exist_ok=True)

        query = ''
        if hasattr(self, 'file_search_entry'):
            query = self.file_search_entry.get().strip().lower()

        raw_items = sorted(os.listdir(DOWNLOAD_DIR), reverse=True)
        items = [i for i in raw_items if (not query or query in i.lower())]

        if not items:
            empty_msg = 'No files match your search.' if query else 'No downloads yet.\nPaste a link and click Download!'
            empty_lbl = ctk.CTkLabel(
                self.files_scroll, text=empty_msg,
                font=ctk.CTkFont(family=FONT_FAMILY, size=14),
                text_color=COLORS['text_muted'], justify='center',
            )
            empty_lbl.pack(pady=60)
            return

        for item_name in items:
            item_path = os.path.join(DOWNLOAD_DIR, item_name)
            is_dir = os.path.isdir(item_path)

            row = ctk.CTkFrame(self.files_scroll, fg_color=COLORS['bg_input'], corner_radius=10, height=52)
            row.pack(fill='x', pady=3, padx=4)
            row.pack_propagate(False)

            # Icon & Detail
            if is_dir:
                icon = '📂'
                files = [f for f in os.listdir(item_path) if os.path.isfile(os.path.join(item_path, f))]
                detail = f'{len(files)} file{"s" if len(files) != 1 else ""}'
            else:
                ext = os.path.splitext(item_name)[1].lower()
                if ext in ('.mp3', '.m4a', '.wav', '.aac', '.flac'):
                    icon = '🎵'
                elif ext in ('.srt', '.vtt'):
                    icon = '📝'
                else:
                    icon = '🎬'
                size_mb = os.path.getsize(item_path) / (1024 * 1024)
                detail = f'{size_mb:.1f} MB'

            # Icon label
            ctk.CTkLabel(
                row, text=f'{icon}  {item_name}',
                font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
                text_color=COLORS['text_primary'],
            ).pack(side='left', padx=14)

            ctk.CTkLabel(
                row, text=f'({detail})',
                font=ctk.CTkFont(family=FONT_FAMILY, size=11),
                text_color=COLORS['text_muted'],
            ).pack(side='left', padx=(2, 0))

            # Action Buttons: Delete, Locate, Play
            del_cmd = (lambda p=item_path: self._delete_item(p))
            ctk.CTkButton(
                row, text='🗑',
                font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                fg_color='transparent', hover_color='#7F1D1D',
                text_color=COLORS['error'], width=34, height=30, corner_radius=6,
                command=del_cmd,
            ).pack(side='right', padx=(2, 10))

            loc_cmd = (lambda p=item_path: self._locate_item(p))
            ctk.CTkButton(
                row, text='📂 Locate',
                font=ctk.CTkFont(family=FONT_FAMILY, size=11),
                fg_color='transparent', hover_color=COLORS['bg_hover'],
                text_color=COLORS['text_secondary'], width=65, height=30, corner_radius=6,
                command=loc_cmd,
            ).pack(side='right', padx=(2, 4))

            open_cmd = (lambda p=item_path: self._open_path(p))
            ctk.CTkButton(
                row, text='▶ Play / Open',
                font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight='bold'),
                fg_color=COLORS['bg_elevated'], hover_color=COLORS['bg_hover'],
                text_color=COLORS['accent'], width=100, height=30, corner_radius=6,
                command=open_cmd,
            ).pack(side='right', padx=(2, 4))

    def _delete_item(self, path):
        if messagebox.askyesno('Confirm Delete', f'Are you sure you want to delete:\n{os.path.basename(path)}?'):
            try:
                if os.path.isdir(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                self._refresh_files()
                self._set_status('Item deleted', COLORS['text_muted'])
            except Exception as e:
                messagebox.showerror('Error', f'Failed to delete: {e}')

    def _locate_item(self, path):
        if platform.system() == 'Windows':
            subprocess.Popen(f'explorer /select,"{os.path.abspath(path)}"')
        else:
            self._open_path(os.path.dirname(path) if os.path.isfile(path) else path)

    def _clear_downloads(self):
        if messagebox.askyesno('Clear Downloads', 'Delete ALL downloaded files? This cannot be undone.'):
            if os.path.exists(DOWNLOAD_DIR):
                shutil.rmtree(DOWNLOAD_DIR)
                os.makedirs(DOWNLOAD_DIR, exist_ok=True)
            self._refresh_files()
            self._set_status('All downloads cleared', COLORS['text_muted'])

    # ──────────────────────────────────────────────────────────────────────────
    # OS & Helper Tools
    # ──────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _open_path(path: str):
        if platform.system() == 'Windows':
            os.startfile(path)
        elif platform.system() == 'Darwin':
            subprocess.Popen(['open', path])
        else:
            subprocess.Popen(['xdg-open', path])

    def _open_downloads_folder(self):
        self._open_path(DOWNLOAD_DIR)

    # ──────────────────────────────────────────────────────────────────────────
    # Auto-Updater & Version Verification
    # ──────────────────────────────────────────────────────────────────────────
    def _check_for_updates(self):
        def worker():
            try:
                url = f'https://raw.githubusercontent.com/Flute22/video_downloader/main/website/version.json?t={int(time.time())}'
                resp = requests.get(url, timeout=5)
                if resp.status_code == 200:
                    data = resp.json()
                    remote_ver = data.get('version', '1.0.0')
                    if self._parse_version(remote_ver) > self._parse_version(APP_VERSION):
                        self.after(0, lambda: self._show_update_dialog(remote_ver, data.get('download_url', '')))
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _manual_check_updates(self):
        self._set_status('Checking for updates...', COLORS['accent'])
        def worker():
            try:
                url = f'https://raw.githubusercontent.com/Flute22/video_downloader/main/website/version.json?t={int(time.time())}'
                resp = requests.get(url, timeout=5)
                if resp.status_code == 200:
                    data = resp.json()
                    remote_ver = data.get('version', '1.0.0')
                    if self._parse_version(remote_ver) > self._parse_version(APP_VERSION):
                        self.after(0, lambda: self._show_update_dialog(remote_ver, data.get('download_url', '')))
                    else:
                        self.after(0, lambda: messagebox.showinfo('Up to Date', f'You are running the latest version of AnyVideo (v{APP_VERSION})!'))
                        self.after(0, lambda: self._set_status('Up to date ✓', COLORS['success']))
            except Exception as e:
                self.after(0, lambda: messagebox.showwarning('Update Check', f'Could not reach update server: {e}'))
                self.after(0, lambda: self._set_status('Update check failed', COLORS['text_muted']))

        threading.Thread(target=worker, daemon=True).start()

    def _parse_version(self, v_str):
        try:
            return tuple(map(int, v_str.strip().split('.')))
        except Exception:
            return (0, 0, 0)

    def _show_update_dialog(self, new_version, download_url):
        if getattr(self, '_update_dialog_open', False):
            return
        self._update_dialog_open = True

        dialog = ctk.CTkToplevel(self)
        dialog.title('Update Available')
        dialog.geometry('460x250')
        dialog.resizable(False, False)
        dialog.attributes('-topmost', True)

        dialog.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - 460) // 2
        y = self.winfo_y() + (self.winfo_height() - 250) // 2
        dialog.geometry(f'+{x}+{y}')

        ctk.CTkLabel(
            dialog, text='🎉 Update Available!',
            font=ctk.CTkFont(family=FONT_FAMILY, size=20, weight='bold'),
            text_color=COLORS['accent'],
        ).pack(pady=(24, 6))

        ctk.CTkLabel(
            dialog, text=f'A new version of AnyVideo (v{new_version}) is available to download.',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            text_color=COLORS['text_primary'],
        ).pack(pady=4)

        btn_row = ctk.CTkFrame(dialog, fg_color='transparent')
        btn_row.pack(pady=(26, 16))

        def on_update():
            if download_url:
                webbrowser.open(download_url)
            dialog.destroy()

        ctk.CTkButton(
            btn_row, text='Download Now',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight='bold'),
            fg_color=COLORS['accent'], hover_color=COLORS['accent_hover'],
            text_color='#000000', width=140, height=40, corner_radius=8,
            command=on_update,
        ).pack(side='left', padx=10)

        ctk.CTkButton(
            btn_row, text='Maybe Later',
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            fg_color=COLORS['bg_input'], hover_color=COLORS['bg_hover'],
            text_color=COLORS['text_primary'], width=140, height=40, corner_radius=8,
            command=dialog.destroy,
        ).pack(side='left', padx=10)

        def on_close():
            self._update_dialog_open = False
            dialog.destroy()

        dialog.protocol('WM_DELETE_WINDOW', on_close)


# ═══════════════════════════════════════════════════════════════════════════════
# Application Entry Point
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == '__main__':
    app = AnyVideoApp()
    app.mainloop()
