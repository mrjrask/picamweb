"use strict";
const video = document.getElementById("video");
const stage = document.getElementById("stage");
const placeholder = document.getElementById("placeholder");
const statusBox = document.getElementById("status");
const statusText = document.getElementById("status-text");
let angle = 0;
let needsStream = true;
try {
  const saved = Number(localStorage.getItem("picam.rotation"));
  if ([0, 90, 180, 270].includes(saved)) angle = saved;
} catch (_) { /* Storage may be disabled in private browsers. */ }

function layout() {
  const quarterTurn = angle % 180 !== 0;
  video.style.width = `${quarterTurn ? stage.clientHeight : stage.clientWidth}px`;
  video.style.height = `${quarterTurn ? stage.clientWidth : stage.clientHeight}px`;
  video.style.transform = `translate(-50%, -50%) rotate(${angle}deg)`;
  document.getElementById("angle").textContent = `${angle}°`;
}
function rotate(degrees) {
  angle = (degrees + 360) % 360;
  try { localStorage.setItem("picam.rotation", String(angle)); } catch (_) { /* Optional. */ }
  layout();
}
document.getElementById("left").addEventListener("click", () => rotate(angle - 90));
document.getElementById("right").addEventListener("click", () => rotate(angle + 90));
document.getElementById("reset").addEventListener("click", () => rotate(0));
new ResizeObserver(layout).observe(stage);
layout();

function disconnected(message) {
  statusBox.className = "status offline";
  statusText.textContent = "Reconnecting";
  document.getElementById("message").textContent = message;
  placeholder.hidden = false;
  video.style.visibility = "hidden";
  needsStream = true;
}
video.addEventListener("load", () => {
  placeholder.hidden = true;
  video.style.visibility = "visible";
});
video.addEventListener("error", () => disconnected("Video interrupted. Reconnecting automatically…"));

async function checkHealth() {
  try {
    const response = await fetch("/api/status", { cache: "no-store", signal: AbortSignal.timeout(4000) });
    const data = await response.json();
    document.getElementById("demo").hidden = !data.demo;
    if (!response.ok || !data.healthy) throw new Error("Camera unavailable");
    statusBox.className = "status live";
    statusText.textContent = data.demo ? "Demo" : "Live";
    if (needsStream) {
      needsStream = false;
      video.src = `/stream.mjpg?t=${Date.now()}`;
    }
    // Some browsers fire an MJPEG load event only when the connection closes.
    if (video.naturalWidth > 0) {
      placeholder.hidden = true;
      video.style.visibility = "visible";
    }
  } catch (_) {
    disconnected("Camera unavailable. Reconnecting automatically…");
    video.removeAttribute("src");
  } finally {
    window.setTimeout(checkHealth, 3000);
  }
}
checkHealth();
