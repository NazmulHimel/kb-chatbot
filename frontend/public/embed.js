/*
 * KB Chatbot widget. Add it to any page:
 *
 *   <script src="https://<chat site>/embed.js" data-key="wk_..." data-lang="en" defer></script>
 *
 * data-key: the public key of a widget key that allows this site (an admin creates it).
 * data-lang: "en" or "bn" (default "en"). Plain JavaScript without dependencies.
 *
 * The chat runs in an iframe from the chat's own site. The button and the frame live in a
 * shadow root, so the page's styles do not reach them, and nothing here styles the page.
 * The frame and this script accept messages only from each other's window and origin.
 */
(function () {
  "use strict";

  var script = document.currentScript || document.querySelector('script[src$="/embed.js"]');
  if (!script || window.__kbbotWidget) return;
  window.__kbbotWidget = true;

  var app = new URL(script.src, location.href).origin;
  var key = script.getAttribute("data-key") || "";
  var lang = script.getAttribute("data-lang") === "bn" ? "bn" : "en";
  if (!key) {
    // The chat would only say that it is not available here.
    console.warn("KB Chatbot: the script needs data-key, the public key of a widget key.");
  }
  var texts = {
    en: { open: "Open the chat", close: "Close the chat", title: "Chat" },
    bn: { open: "চ্যাট খুলুন", close: "চ্যাট বন্ধ করুন", title: "চ্যাট" },
  }[lang];
  var icons = {
    chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/>',
    close: '<path d="M18 6 6 18M6 6l12 12"/>',
  };
  var css = [
    ".bubble{all:initial;box-sizing:border-box;width:56px;height:56px;border-radius:50%;",
    "background:#18181b;color:#fff;display:flex;align-items:center;justify-content:center;",
    "cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.25)}",
    ".bubble:focus-visible{outline:3px solid #93c5fd;outline-offset:2px}",
    ".bubble svg{all:initial;display:block;width:26px;height:26px;fill:none;stroke:currentColor;",
    "stroke-width:2;stroke-linecap:round;stroke-linejoin:round}",
    ".frame{all:initial;box-sizing:border-box;position:absolute;right:0;bottom:72px;display:block;",
    "width:min(380px,calc(100vw - 40px));height:min(600px,calc(100vh - 112px));",
    "border-radius:16px;overflow:hidden;background:#fff;box-shadow:0 12px 40px rgba(0,0,0,.25)}",
    ".frame[hidden]{display:none}",
    "iframe{all:initial;display:block;width:100%;height:100%;border:0}",
    "@media (max-width:480px){.frame{position:fixed;inset:0;width:100%;height:100%;",
    "border-radius:0}.bubble[aria-expanded=true]{display:none}}",
  ].join("");

  // Inline and important: page rules such as `* { display: none !important }` lose to these.
  var host = document.createElement("kbbot-chat");
  var position = {
    all: "initial",
    display: "block",
    position: "fixed",
    right: "20px",
    bottom: "20px",
    "z-index": "2147483000",
  };
  for (var name in position) host.style.setProperty(name, position[name], "important");

  var root = host.attachShadow({ mode: "open" });
  root.innerHTML =
    "<style>" +
    css +
    '</style><div class="frame" hidden></div>' +
    '<button type="button" class="bubble" aria-expanded="false"></button>';
  var frame = root.querySelector(".frame");
  var bubble = root.querySelector(".bubble");
  var iframe = null;
  var ready = false; // the chat in the frame listens to messages

  function showIcon(open) {
    bubble.setAttribute("aria-expanded", String(open));
    bubble.setAttribute("aria-label", open ? texts.close : texts.open);
    bubble.title = open ? texts.close : texts.open;
    bubble.innerHTML =
      '<svg viewBox="0 0 24 24" aria-hidden="true">' + (open ? icons.close : icons.chat) + "</svg>";
  }

  function tellOpened() {
    iframe.contentWindow.postMessage({ type: "kbbot:opened" }, app);
  }

  function open() {
    if (!iframe) {
      iframe = document.createElement("iframe");
      iframe.title = texts.title;
      iframe.src =
        app +
        "/widget?key=" +
        encodeURIComponent(key) +
        "&lang=" +
        lang +
        "&parent=" +
        encodeURIComponent(location.origin);
      frame.appendChild(iframe);
    }
    frame.hidden = false;
    showIcon(true);
    iframe.focus();
    if (ready) tellOpened();
  }

  function close() {
    frame.hidden = true;
    showIcon(false);
    bubble.focus();
  }

  bubble.addEventListener("click", function () {
    if (frame.hidden) open();
    else close();
  });

  window.addEventListener("message", function (event) {
    if (!iframe || event.source !== iframe.contentWindow || event.origin !== app) return;
    var type = event.data && event.data.type;
    if (type === "kbbot:close") close();
    if (type === "kbbot:ready") {
      ready = true;
      if (!frame.hidden) tellOpened();
    }
  });

  showIcon(false);
  (document.body || document.documentElement).appendChild(host);
})();
