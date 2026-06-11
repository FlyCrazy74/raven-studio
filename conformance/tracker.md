# CATEGORY PATTERN — CALENDAR / TRACKER / PLANNER

Use this when the Creator asks for a tracker: a habit tracker, chore chart, workout log, countdown, weekly planner, checklist that remembers.

## SHAPE
- Surface + a little logic (inline JS is fine; no separate control.js needed unless large). Manifest `capabilities: {}`.
- Saves state ON THE DEVICE with `localStorage` — this needs NO capability and NO network. That is how a Ravelet "remembers" for the User.
- Phone-first: a title, a list of items/days, tap to toggle/increment, a clear way to add or reset.

## RULES
- Persist with `localStorage.getItem` / `setItem`, JSON-encoding the state. Load on start, save on every change.
- No network, no remote anything. All offline.
- Keep the data model tiny and obvious. Handle the empty state (first run) gracefully.
- Make toggles big and finger-friendly; show progress simply (e.g. a count or a row of day cells).

## MINIMAL EXAMPLE (a habit tracker that remembers, 7-day row)
```manifest.json
{ "name": "Habit Tracker", "version": "1.0.0", "capabilities": {} }
```

```index.html
<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Habit Tracker</title>
<style>
  body{margin:0;font-family:system-ui,sans-serif;background:#0f141b;color:#e6edf3;padding:20px}
  h1{font-size:22px;margin:0 0 4px}
  p{color:#9aa7b4;margin:0 0 18px;font-size:14px}
  .days{display:flex;gap:8px;flex-wrap:wrap}
  .day{flex:1;min-width:38px;aspect-ratio:1;border-radius:10px;border:1px solid #2c3845;
       background:#141a22;display:flex;align-items:center;justify-content:center;
       font-size:13px;cursor:pointer;user-select:none}
  .day.on{background:#0f2417;border-color:#3fb950;color:#3fb950;font-weight:700}
  .row{margin-top:18px;display:flex;gap:10px;align-items:center}
  button{padding:10px 16px;border:0;border-radius:10px;background:#222c38;color:#e6edf3;cursor:pointer}
  #count{color:#3fb950;font-weight:700}
</style></head>
<body>
  <h1>My Habit</h1>
  <p>Tap a day when you do it. It saves on this device.</p>
  <div class="days" id="days"></div>
  <div class="row"><span>Done: <span id="count">0</span>/7</span><button id="reset">Reset week</button></div>
  <script>
    var KEY='raven.habit.v1';
    var DAYS=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
    var state=JSON.parse(localStorage.getItem(KEY)||'null')||[false,false,false,false,false,false,false];
    var wrap=document.getElementById('days');
    function save(){localStorage.setItem(KEY,JSON.stringify(state));}
    function render(){
      wrap.innerHTML='';
      state.forEach(function(on,i){
        var d=document.createElement('div');
        d.className='day'+(on?' on':'');d.textContent=DAYS[i];
        d.addEventListener('click',function(){state[i]=!state[i];save();render();});
        wrap.appendChild(d);
      });
      document.getElementById('count').textContent=state.filter(Boolean).length;
    }
    document.getElementById('reset').addEventListener('click',function(){
      state=[false,false,false,false,false,false,false];save();render();
    });
    render();
  </script>
</body></html>
```

Build in this spirit: self-contained, remembers via localStorage, phone-sized, no network, capabilities empty. Adapt the items/days/labels to what the Creator asked for (chores, workouts, a countdown, a checklist).
