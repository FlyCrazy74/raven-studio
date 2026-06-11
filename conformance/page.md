# CATEGORY PATTERN — SIMPLE PAGE / LANDING / LINK HUB

Use this when the Creator asks for a page: a personal page, a one-pager, a portfolio, a "link in bio", an announcement, a simple message.

## SHAPE
- Surface only. Usually NO `control.js` needed. Manifest `capabilities: {}`.
- One `index.html`: a centered column, a heading, some text, optional buttons/links, clean styling in a `<style>` tag.
- Phone-first: a single vertical column, large readable text, comfortable spacing, tap targets ≥44px.

## RULES
- Any buttons do something local (scroll, toggle, copy text to clipboard via `navigator.clipboard`, reveal a section). NO external links that fetch data; a link to an external site as an `<a href>` the User taps is fine, but the page itself must not call the network.
- No remote fonts/images/scripts. If you want an icon, use a Unicode/emoji character or inline SVG.
- Keep it self-contained and offline.

## MINIMAL EXAMPLE (a page with a heading and a working button)
```manifest.json
{ "name": "Hello Page", "version": "1.0.0", "capabilities": {} }
```

```index.html
<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hello</title>
<style>
  body{margin:0;font-family:system-ui,sans-serif;background:#0f141b;color:#e6edf3;
       display:flex;min-height:100vh;align-items:center;justify-content:center;text-align:center}
  .card{padding:28px;max-width:340px}
  h1{font-size:28px;margin:0 0 12px}
  p{color:#9aa7b4;line-height:1.5}
  button{margin-top:18px;padding:12px 20px;font-size:16px;border:0;border-radius:10px;
         background:#3b82f6;color:#fff;cursor:pointer}
  #msg{margin-top:14px;color:#3fb950;min-height:20px}
</style></head>
<body>
  <div class="card">
    <h1>Hello 👋</h1>
    <p>Welcome to my little page.</p>
    <button id="b">Say hi</button>
    <div id="msg"></div>
  </div>
  <script>
    document.getElementById('b').addEventListener('click',function(){
      document.getElementById('msg').textContent='Hi there!';
    });
  </script>
</body></html>
```

Build in this spirit: complete, self-contained, phone-sized, no network, capabilities empty.
