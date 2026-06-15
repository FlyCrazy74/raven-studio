/* RAVEN plugin: Voice (PLUGIN-SYSTEM-01 + INPUTBAR-01).
   Host<->plugin contract: push {id, mount(ctx)} onto window.RAVEN_PLUGINS; the host harness calls
   mount({slot, host}) after load. host API: setInput(text), submit(), onReply(cb).
   ONE VOICE PATH: if the host already has a standard-bar mic ([data-raven-mic]), this WIRES that
   button (no second button -> no double-up); otherwise it creates its own mic button in the slot.
   Uses ONLY the browser Web Speech API (no fetch/eval) -> declares microphone + network. */
(function () {
  window.RAVEN_PLUGINS = window.RAVEN_PLUGINS || [];
  window.RAVEN_PLUGINS.push({
    id: "voice",
    mount: function (ctx) {
      var slot = ctx && ctx.slot, host = (ctx && ctx.host) || {};
      var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;

      // --- TTS: read each reply aloud ---
      if (typeof host.onReply === "function") {
        host.onReply(function (text) {
          try { if (window.speechSynthesis && text) window.speechSynthesis.speak(new SpeechSynthesisUtterance(String(text))); } catch (e) {}
        });
      }

      // --- STT: transcript -> fill input + submit ---
      function startSTT(btn) {
        if (!Rec) { if (btn) { btn.textContent = "🎤✕"; btn.title = "Speech recognition not available in this browser"; } return; }
        try {
          var rec = new Rec();
          rec.lang = "en-US"; rec.interimResults = false; rec.maxAlternatives = 1;
          window.__ravenVoiceRec = rec;
          rec.onresult = function (ev) {
            var t = ev.results[0][0].transcript;
            if (typeof host.setInput === "function") host.setInput(t);
            if (typeof host.submit === "function") host.submit();
          };
          rec.onend = function () { if (btn) btn.classList && btn.classList.remove("rec"); };
          rec.onerror = function () { if (btn) btn.classList && btn.classList.remove("rec"); };
          rec.start();
          if (btn && btn.classList) btn.classList.add("rec");
        } catch (e) {}
      }

      // ONE VOICE PATH: prefer wiring the standard bar's existing mic button.
      var existing = document.querySelector("[data-raven-mic]");
      if (existing) {
        existing.onclick = function () { startSTT(existing); };   // replace the host's placeholder handler
        existing.setAttribute("data-voice-wired", "1");
        existing.title = "Voice input (speech-to-text)";
        window.__ravenMicWired = true;
      } else {
        var btn = document.createElement("button");
        btn.type = "button"; btn.textContent = "🎤"; btn.title = "Speak (voice input)";
        btn.setAttribute("data-raven-plugin", "voice");
        btn.style.cssText = "margin:6px;padding:8px 12px;border-radius:9px;border:1px solid #2c3845;background:#161b22;color:#e6edf3;cursor:pointer;font-size:16px";
        btn.onclick = function () { startSTT(btn); };
        if (slot) slot.appendChild(btn);
        window.__ravenMicWired = true;
      }
      window.__ravenVoiceMounted = true;
    }
  });
})();
