"""Self-contained gallery pages. No build step and no external assets."""

from __future__ import annotations

_SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Frame</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #12110f;
    --bg-2: #1c1a17;
    --ink: #0e0d0b;
    --line: rgba(243, 236, 223, 0.12);
    --text: #f4efe6;
    --muted: #a79f92;
    --gold: #e6c27a;
    --gold-ink: #2a2112;
    --danger: #e7b2a8;
    --pad: 28px;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; min-height: 100%; }
  body {
    background:
      radial-gradient(1100px 420px at 8% -10%, rgba(230, 194, 122, 0.09), transparent 55%),
      var(--bg);
    color: var(--text);
    font-family: "Avenir Next", "Segoe UI", system-ui, sans-serif;
  }
  [hidden] { display: none !important; }
  button, input, label { font: inherit; }
  .mark {
    margin: 0;
    font-family: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
    font-size: 32px;
    font-weight: 500;
    letter-spacing: -0.03em;
  }
  .gate {
    min-height: 100vh;
    display: grid;
    place-items: center;
    padding: 24px;
  }
  .panel { width: min(100%, 400px); }
  h1 { margin: 8px 0 22px; font-size: 16px; font-weight: 400; }
  .lede { color: var(--muted); line-height: 1.45; }
  label { display: block; margin-bottom: 8px; color: var(--muted); font-size: 13px; }
  input[type="password"], input[type="text"] {
    width: 100%;
    background: var(--ink);
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 12px;
    padding: 12px 14px;
    font-size: 16px;
  }
  input:focus { outline: 2px solid rgba(230, 194, 122, 0.5); border-color: transparent; }
  .show { display: flex; align-items: center; gap: 8px; margin-top: 12px; color: var(--muted); font-size: 13px; }
  .show input { accent-color: var(--gold); }
  .error { min-height: 1.2em; margin: 12px 0 0; color: var(--danger); font-size: 14px; }
  .primary, .upload {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: var(--gold);
    color: var(--gold-ink);
    border: 0;
    border-radius: 999px;
    padding: 10px 16px;
    font-size: 14px;
    font-weight: 650;
    cursor: pointer;
  }
  .panel .primary { width: 100%; margin-top: 16px; padding: 12px 16px; }
  .ghost {
    background: transparent;
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 10px 16px;
    font-size: 14px;
    cursor: pointer;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 22px var(--pad) 8px;
  }
  .sub { margin: 4px 0 0; color: var(--muted); font-size: 13px; }
  .actions { display: flex; gap: 10px; align-items: center; }
  .file {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
  }
  .status { min-height: 1.2em; margin: 8px var(--pad) 0; color: var(--muted); font-size: 13px; }
  .status.error { color: var(--danger); }
  .progress { height: 3px; margin: 10px var(--pad) 0; background: rgba(255,255,255,0.08); border-radius: 99px; overflow: hidden; }
  .progress span { display: block; height: 100%; width: 0; background: var(--gold); }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 260px), 1fr));
    gap: 18px;
    padding: 18px var(--pad) 56px;
  }
  .card {
    background: var(--bg-2);
    border: 1px solid var(--line);
    border-radius: 16px;
    overflow: hidden;
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.28);
  }
  .zoom {
    display: block;
    width: 100%;
    padding: 0;
    border: 0;
    background: #000;
    cursor: zoom-in;
  }
  .zoom img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; background: #000; }
  .caption { margin: 12px 14px 0; min-height: 1.35em; font-size: 14px; line-height: 1.35; }
  .foot { display: flex; justify-content: flex-end; padding: 4px 8px 8px; }
  .delete { background: transparent; border: 0; color: var(--muted); font-size: 13px; cursor: pointer; padding: 6px 8px; }
  .delete:hover { color: var(--danger); }
  .empty { margin: 12px var(--pad) 40px; color: var(--muted); }
  .drop {
    position: fixed;
    inset: 12px;
    z-index: 30;
    display: flex;
    align-items: center;
    justify-content: center;
    text-align: center;
    border: 1.5px dashed rgba(230, 194, 122, 0.85);
    border-radius: 20px;
    background: rgba(18, 17, 15, 0.9);
    pointer-events: none;
  }
  .drop strong { display: block; font-size: 28px; font-family: Georgia, serif; font-weight: 500; }
  .drop span { color: var(--muted); }
  .lightbox {
    position: fixed;
    inset: 0;
    z-index: 20;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 48px 16px 24px;
    background: rgba(8, 7, 6, 0.92);
  }
  .lightbox figure { margin: 0; max-width: min(1100px, 100%); }
  .lightbox img {
    display: block;
    max-width: 92vw;
    max-height: 80vh;
    width: auto;
    height: auto;
    margin: 0 auto;
    box-shadow: 0 24px 80px rgba(0, 0, 0, 0.45);
  }
  .lightbox figcaption { margin-top: 14px; text-align: center; font-size: 16px; }
  .close {
    position: absolute;
    top: 16px;
    right: 16px;
    background: transparent;
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 8px 14px;
    cursor: pointer;
  }
  @media (max-width: 700px) {
    :root { --pad: 16px; }
    .mark { font-size: 28px; }
    header { align-items: flex-start; padding-top: 16px; }
    .actions { flex-wrap: wrap; justify-content: flex-end; }
  }
</style>
</head>
<body>
__BODY__
</body>
</html>
"""

_LOGIN = """
<main class="gate">
  <form class="panel" id="login">
    <p class="mark">Frame</p>
    <h1 class="lede">Sign in with the frame token.</h1>
    <label for="token">Token</label>
    <input id="token" name="token" type="password" autocomplete="current-password" required autofocus>
    <label class="show"><input id="show" type="checkbox"> Show token</label>
    <p id="error" class="error" role="alert"></p>
    <button class="primary" type="submit">Sign in</button>
  </form>
</main>
<script>
document.getElementById("show").addEventListener("change", function (event) {
  document.getElementById("token").type = event.target.checked ? "text" : "password";
});
document.getElementById("login").addEventListener("submit", function (event) {
  event.preventDefault();
  var token = document.getElementById("token").value;
  var error = document.getElementById("error");
  error.textContent = "";
  fetch("/api/login", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({token: token})
  }).then(function (res) {
    if (!res.ok) {
      error.textContent = "That token was not accepted.";
      return;
    }
    location.reload();
  }).catch(function () {
    error.textContent = "Could not reach the frame.";
  });
});
</script>
"""

_APP = """
<div id="drop" class="drop" hidden>
  <div><strong>Drop photos</strong><span>JPG, HEIC, or PNG</span></div>
</div>
<header>
  <div>
    <p class="mark">Frame</p>
    <p class="sub" id="count"></p>
  </div>
  <div class="actions">
    <label class="upload">Upload
      <input id="files" class="file" type="file" accept=".jpg,.jpeg,.heic,.heif,.png,image/jpeg,image/png,image/heic,image/heif" multiple>
    </label>
    <button class="ghost" type="button" id="signout">Sign out</button>
  </div>
</header>
<p id="status" class="status" role="status"></p>
<div id="progress" class="progress" hidden><span></span></div>
<main id="grid" class="grid"></main>
<p id="empty" class="empty" hidden>No photos yet. Upload one, or drop it anywhere on the page.</p>
<div id="lightbox" class="lightbox" hidden>
  <button type="button" class="close" id="close">Close</button>
  <figure>
    <img id="light-img" alt="">
    <figcaption id="light-cap"></figcaption>
  </figure>
</div>
<script>
function setStatus(text, isError) {
  var el = document.getElementById("status");
  el.textContent = text || "";
  el.className = isError ? "status error" : "status";
}
function setProgress(ratio) {
  var bar = document.getElementById("progress");
  bar.hidden = false;
  bar.firstElementChild.style.width = Math.round(ratio * 100) + "%";
}
function clearProgress() {
  var bar = document.getElementById("progress");
  bar.hidden = true;
  bar.firstElementChild.style.width = "0";
}
function supported(file) {
  var name = (file.name || "").toLowerCase();
  var type = (file.type || "").toLowerCase();
  if (name.endsWith(".jpg") || name.endsWith(".jpeg") || name.endsWith(".heic") || name.endsWith(".heif") || name.endsWith(".png")) return true;
  return type === "image/jpeg" || type === "image/png" || type === "image/heic" || type === "image/heif";
}
function headerName(name) {
  var out = "";
  for (var i = 0; i < name.length; i++) {
    var code = name.charCodeAt(i);
    if (code >= 32 && code < 127) out += name.charAt(i);
  }
  return out || "photo.jpg";
}
function safeUrl(url) {
  if (typeof url !== "string" || url.indexOf("/photos/") !== 0) return "";
  if (url.indexOf("..") !== -1) return "";
  return url;
}
function errorText(xhr) {
  try {
    var body = JSON.parse(xhr.responseText);
    if (body && body.error) return body.error;
  } catch (err) {}
  return "Upload failed";
}
function sendFile(file, onProgress) {
  return new Promise(function (resolve, reject) {
    var xhr = new XMLHttpRequest();
    xhr.open("POST", "/upload");
    xhr.setRequestHeader("X-Filename", headerName(file.name));
    xhr.setRequestHeader("Content-Type", file.type || "application/octet-stream");
    xhr.upload.onprogress = function (event) {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
    };
    xhr.onload = function () {
      if (xhr.status === 401) { location.reload(); return; }
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new Error(errorText(xhr)));
    };
    xhr.onerror = function () { reject(new Error("Could not upload")); };
    xhr.send(file);
  });
}
function loadImage(file) {
  return new Promise(function (resolve, reject) {
    var url = URL.createObjectURL(file);
    var img = new Image();
    img.onload = function () { URL.revokeObjectURL(url); resolve(img); };
    img.onerror = function () { URL.revokeObjectURL(url); reject(new Error("Could not read " + file.name)); };
    img.src = url;
  });
}
function prepare(file) {
  var name = file.name.toLowerCase();
  var type = (file.type || "").toLowerCase();
  if (!(name.endsWith(".png") || type === "image/png")) return Promise.resolve(file);
  return loadImage(file).then(function (img) {
    var canvas = document.createElement("canvas");
    canvas.width = img.naturalWidth || img.width;
    canvas.height = img.naturalHeight || img.height;
    canvas.getContext("2d").drawImage(img, 0, 0);
    return new Promise(function (resolve, reject) {
      canvas.toBlob(function (blob) {
        if (!blob) { reject(new Error("Could not read " + file.name)); return; }
        var jpegName = name.endsWith(".png") ? file.name.slice(0, -4) + ".jpg" : file.name + ".jpg";
        resolve(new File([blob], jpegName, {type: "image/jpeg"}));
      }, "image/jpeg", 0.92);
    });
  });
}
function uploadAll(fileList) {
  var incoming = Array.prototype.slice.call(fileList || []);
  var files = incoming.filter(supported);
  var skipped = incoming.length - files.length;
  if (!files.length) {
    setStatus("Use a JPG, HEIC, or PNG.", true);
    return Promise.resolve();
  }
  var errors = [];
  var chain = Promise.resolve();
  files.forEach(function (file, index) {
    chain = chain.then(function () {
      setStatus("Uploading " + (index + 1) + " of " + files.length + " · " + file.name);
      return prepare(file).then(function (payload) {
        return sendFile(payload, function (ratio) {
          setProgress((index + ratio) / files.length);
        });
      }).catch(function () {
        errors.push(file.name);
      });
    });
  });
  return chain.then(function () {
    clearProgress();
    document.getElementById("files").value = "";
    return load();
  }).then(function () {
    if (errors.length) setStatus("Could not add " + errors.join(", "), true);
    else if (skipped) setStatus("Added " + files.length + ". Skipped " + skipped + ".");
    else setStatus(files.length === 1 ? "Added 1 photo." : "Added " + files.length + " photos.");
  });
}
function render(photos) {
  var grid = document.getElementById("grid");
  grid.replaceChildren();
  document.getElementById("count").textContent = photos.length === 1 ? "1 photo" : photos.length + " photos";
  document.getElementById("empty").hidden = photos.length !== 0;
  photos.forEach(function (photo) {
    var card = document.createElement("article");
    card.className = "card";
    var zoom = document.createElement("button");
    zoom.type = "button";
    zoom.className = "zoom";
    var img = document.createElement("img");
    img.alt = photo.caption || "Photo";
    img.loading = "lazy";
    img.src = safeUrl(photo.render_url);
    zoom.appendChild(img);
    zoom.addEventListener("click", function () { openLight(img.src, photo.caption || ""); });
    var cap = document.createElement("p");
    cap.className = "caption";
    cap.textContent = photo.caption || "";
    var foot = document.createElement("div");
    foot.className = "foot";
    var del = document.createElement("button");
    del.type = "button";
    del.className = "delete";
    del.textContent = "Delete";
    del.addEventListener("click", function (event) {
      event.stopPropagation();
      removePhoto(photo.filename);
    });
    foot.appendChild(del);
    card.appendChild(zoom);
    card.appendChild(cap);
    card.appendChild(foot);
    grid.appendChild(card);
  });
}
function load() {
  return fetch("/api/photos").then(function (res) {
    if (res.status === 401) { location.reload(); return null; }
    if (!res.ok) throw new Error("Could not load photos");
    return res.json();
  }).then(function (photos) {
    if (photos) render(photos);
  }).catch(function (err) {
    setStatus(err.message || "Could not load photos", true);
  });
}
function removePhoto(filename) {
  if (!filename || filename.indexOf("/") !== -1 || filename.indexOf("\\\\") !== -1) return;
  if (!window.confirm("Delete this photo? The original file is removed too.")) return;
  fetch("/api/photos/" + encodeURIComponent(filename), {method: "DELETE"}).then(function (res) {
    if (res.status === 401) { location.reload(); return; }
    if (!res.ok) { setStatus("Could not delete that photo.", true); return; }
    return load();
  }).catch(function () {
    setStatus("Could not delete that photo.", true);
  });
}
function openLight(src, caption) {
  var img = document.getElementById("light-img");
  img.src = src;
  img.alt = caption || "Photo";
  document.getElementById("light-cap").textContent = caption || "";
  document.getElementById("lightbox").hidden = false;
}
function closeLight() {
  document.getElementById("lightbox").hidden = true;
  document.getElementById("light-img").removeAttribute("src");
}
function draggingFiles(event) {
  var types = event.dataTransfer && event.dataTransfer.types;
  if (!types) return false;
  for (var i = 0; i < types.length; i++) {
    if (types[i] === "Files") return true;
  }
  return false;
}
var dragDepth = 0;
document.getElementById("files").addEventListener("change", function (event) {
  uploadAll(event.target.files);
});
document.getElementById("signout").addEventListener("click", function () {
  fetch("/api/logout", {method: "POST"}).then(function () { location.reload(); });
});
document.getElementById("close").addEventListener("click", closeLight);
document.getElementById("lightbox").addEventListener("click", function (event) {
  if (event.target === document.getElementById("lightbox")) closeLight();
});
document.addEventListener("keydown", function (event) {
  if (event.key === "Escape") closeLight();
});
document.addEventListener("dragenter", function (event) {
  if (!draggingFiles(event)) return;
  event.preventDefault();
  dragDepth += 1;
  document.getElementById("drop").hidden = false;
});
document.addEventListener("dragover", function (event) {
  if (!draggingFiles(event)) return;
  event.preventDefault();
});
document.addEventListener("dragleave", function (event) {
  if (!draggingFiles(event)) return;
  dragDepth -= 1;
  if (dragDepth <= 0) {
    dragDepth = 0;
    document.getElementById("drop").hidden = true;
  }
});
document.addEventListener("drop", function (event) {
  if (!draggingFiles(event)) return;
  event.preventDefault();
  dragDepth = 0;
  document.getElementById("drop").hidden = true;
  var files = event.dataTransfer && event.dataTransfer.files;
  if (files && files.length) uploadAll(files);
});
load();
</script>
"""


def home_page(signed_in: bool) -> str:
    body = _APP if signed_in else _LOGIN
    return _SHELL.replace("__BODY__", body)
