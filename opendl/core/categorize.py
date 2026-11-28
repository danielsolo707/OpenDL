"""Auto file categorization (Ario-style)."""
from __future__ import annotations

CATEGORIES = {
    "Video": {"mp4","mkv","avi","mov","webm","flv","m4v","wmv","mpg","mpeg","m2v","3gp","3g2","ts","mts","m2ts","vob","asf"},
    "Music": {"mp3","flac","wav","aac","ogg","m4a","opus","wma","aiff","aif","alac","ape","amr","oga","mka","mid","midi"},
    "Document": {"pdf","doc","docx","txt","epub","odt","rtf","xls","xlsx","ods","csv","ppt","pptx","odp","html","htm","md","tex","mobi","azw","azw3","djvu"},
    "Archive": {"zip","zipx","rar","7z","tar","gz","xz","bz2","tgz","tbz","tbz2","txz","zst","cab","iso","jar"},
    "Program": {"exe","msi","apk","deb","rpm","app","dmg","pkg","bin","run","appimage","ipa","appx","msix","sh","bat","cmd","ps1"},
    "Image": {"png","jpg","jpeg","gif","bmp","webp","svg","tiff","ico","heic"},
}


def categorize(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    for cat, exts in CATEGORIES.items():
        if ext in exts:
            return cat
    return "Other"


def category_dir(category: str, base: str) -> str:
    import os
    return os.path.join(base, category)
