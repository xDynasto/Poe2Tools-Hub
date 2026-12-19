"""Kleine Helfer für öffentliche GitHub-Releases (ohne Token)."""

import json
import re
import urllib.request

UA = "poe2tools-hub/1.0 (personal desktop tool)"


def _open(url, timeout=30, accept="application/vnd.github+json"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    return urllib.request.urlopen(req, timeout=timeout)


def latest_release(repo):
    """-> {"tag": "v1.0.101", "version": "1.0.101", "assets": {name: url}}

    Erst die GitHub-API (60 Anfragen/Stunde ohne Login), bei Rate-Limit
    Fallback über die Weiterleitung von /releases/latest.
    """
    try:
        with _open(f"https://api.github.com/repos/{repo}/releases/latest") as r:
            d = json.loads(r.read().decode("utf-8"))
        tag = d["tag_name"]
        assets = {a["name"]: a["browser_download_url"] for a in d.get("assets", [])}
        return {"tag": tag, "version": tag.lstrip("vV"), "assets": assets}
    except Exception:
        with _open(f"https://github.com/{repo}/releases/latest", accept="text/html") as r:
            final = r.geturl()                       # .../releases/tag/v1.0.101
        m = re.search(r"/releases/tag/([^/?#]+)", final)
        if not m:
            raise RuntimeError(f"Keine Release-Info für {repo}")
        tag = urllib.request.unquote(m.group(1))
        return {"tag": tag, "version": tag.lstrip("vV"), "assets": {}}


def raw_url(repo, ref, path):
    return f"https://raw.githubusercontent.com/{repo}/{ref}/{urllib.request.quote(path)}"


def download(url, dest, allowed_prefixes, timeout=300, progress=None):
    """Lädt url nach dest. Nur von erlaubten Adressen (Schutz vor manipulierten Links)."""
    if not any(url.startswith(p) for p in allowed_prefixes):
        raise RuntimeError(f"Download-Adresse nicht erlaubt: {url}")
    tmp = dest + ".part"
    with _open(url, timeout=timeout, accept="application/octet-stream") as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done / total)
    import os
    os.replace(tmp, dest)
    return dest


def vtuple(v):
    out = []
    for p in re.split(r"[.\-]", str(v).strip().lstrip("vV")):
        m = re.match(r"(\d+)(.*)", p)
        if m:
            out.append(int(m.group(1)))
            if m.group(2):
                out.append(m.group(2))     # 1.0.0a > 1.0.0
        else:
            out.append(p)
    return tuple((0, x) if isinstance(x, int) else (1, x) for x in out)


def newer(remote, local):
    if not local:
        return True
    return vtuple(remote) > vtuple(local)
