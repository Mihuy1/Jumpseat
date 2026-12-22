"""Made-up pages for longer tasks and for sliders. Each keeps what happened in `S`, which `Task.check` looks at.

The game is labelled as such games are: a picture per tile, and no text field."""
from __future__ import annotations

from html import escape as e

GAME = """<style>.row{display:flex;gap:6px;margin:6px}.tile{width:52px;height:52px;border:2px solid #999;font:bold 28px Arial;
text-align:center;line-height:48px}.keys button{width:34px;height:40px;margin:2px}.keys .wide{width:70px}</style>
<main><h1>Five Letters</h1><p>Guess the word in six tries.</p><div id=toast role=status></div><div id=board></div>
<div class=keys id=keys role=group aria-label=Keyboard></div>
<div id=end role=dialog aria-modal=true aria-label="Game over" hidden style="position:fixed;top:120px;left:500px;
background:#fff;border:2px solid #333;padding:30px"><p id=said></p></div></main><script>
const WORD="%s",NTH=["1st","2nd","3rd","4th","5th"],S={guesses:[],won:false,over:false};let now="",busy=false;
const tile=(r,c)=>document.getElementById("t"+r+c);
const say=(r,c,ch,how)=>{const t=tile(r,c);t.textContent=ch;t.ariaLabel=NTH[c]+" letter, "+(ch?ch+(how?", "+how:""):"empty")};
for(let r=0;r<6;r++){const row=document.createElement("div");row.className="row";row.role="group";row.ariaLabel="Row "+(r+1);
for(let c=0;c<5;c++){const w=document.createElement("div");w.style.animationDelay=c+"00ms";w.innerHTML=
`<div class=tile role=img aria-roledescription=tile id=t${r}${c}></div>`;row.append(w)}board.append(row);
for(let c=0;c<5;c++)say(r,c,"")}
for(const k of [..."qwertyuiopasdfghjklzxcvbnm","enter","backspace"]){const b=document.createElement("button");
b.textContent=k;b.ariaLabel=k;b.id="k"+k;if(k.length>1)b.className="wide";b.onclick=()=>press(k);keys.append(b)}
function press(k){if(busy||S.over)return;const r=S.guesses.length;
if(k=="backspace"){now=now.slice(0,-1);say(r,now.length,"");return}
if(k=="enter"){if(now.length<5)return note("Not enough letters");
if(!/[aeiouy]/.test(now)||S.guesses.includes(now))return note("Not in word list");return judge(r)}
if(now.length<5){say(r,now.length,k.toUpperCase());now+=k}}
function note(t){toast.textContent=t;setTimeout(()=>toast.textContent="",1500)}
function judge(r){busy=true;const g=now,left=[...WORD],how=Array(5).fill("absent");now="";
for(let i=0;i<5;i++)if(g[i]==WORD[i]){how[i]="correct";left[left.indexOf(g[i])]=""}
for(let i=0;i<5;i++)if(how[i]=="absent"&&left.includes(g[i])){how[i]="present in another position";left[left.indexOf(g[i])]=""}
for(let i=0;i<5;i++)setTimeout(()=>{say(r,i,g[i].toUpperCase(),how[i]);document.getElementById("k"+g[i]).ariaLabel=g[i]+" "+how[i]},300*(i+1));
setTimeout(()=>{busy=false;S.guesses.push(g);S.won=g==WORD;S.over=S.won||S.guesses.length==6;
if(S.over){said.textContent=S.won?"You found it: "+WORD:"The word was "+WORD;end.hidden=false}},1700)}
document.addEventListener("keydown",v=>{if(v.metaKey||v.ctrlKey)return;const k=v.key.toLowerCase();
if(/^([a-z]|enter|backspace)$/.test(k)){press(k);v.preventDefault()}})</script>"""

FIELDS = [("First name", "text"), ("Last name", "text"), ("Email", "email"), ("Phone", "tel"), ("Street address", "text"),
          ("Postal code", "text"), ("City", "text"), ("Company", "text"), ("Allergies", "text")]
FORM = ("<style>form label{display:block;margin:7px 0}form input[type=text],form input[type=email],form input[type=tel]"
        "{width:300px}</style><main><h1>Workshop details</h1><form id=f>"
        + "".join(f"<label>{n} <input type={t} name='{n}'></label>" for n, t in FIELDS)
        + "<fieldset><legend>Lunch</legend><label><input type=radio name=Lunch value=Meat>Meat</label>"
        "<label><input type=radio name=Lunch value=Vegetarian>Vegetarian</label></fieldset>"
        "<label><input type=checkbox name=Parking>I need a parking space</label>"
        "<button>Save details</button></form><p id=saved></p></main><script>const S={saved:null};f.onsubmit=v=>{"
        "v.preventDefault();S.saved=Object.fromEntries(new FormData(f));f.hidden=true;saved.textContent='Your details are saved.'}"
        "</script>")

CABINS = [("Birch Cabin", "142", "a stove"), ("Heron Cabin", "118", "a rowing boat"), ("Moss Cabin", "163", "a sauna"),
          ("Otter Cabin", "97", "a small jetty")]

SLIDERS = """<style>.bar{position:relative;width:320px;height:18px;background:#bbb;margin:14px 0}.knob{position:absolute;
top:-3px;width:22px;height:22px;background:#345}label{display:block;margin:14px 0}</style><main><h1>Player</h1>
<label>Volume <input id=volume type=range value=30 style="width:300px"></label>
<label>Playback speed <input id=speed type=range min=0.5 max=2 step=0.25 value=1 style="width:300px"></label>
<label>Bass <input id=bass type=range value=50 style="writing-mode:vertical-lr;direction:rtl;height:110px"></label>
<div class=bar style="height:8px"><div class=knob id=light role=slider tabindex=0 aria-label="Brightness" aria-valuemin=0
aria-valuemax=100 aria-valuenow=40 style="left:40%"></div></div>
<div class=bar id=seek role=slider aria-label="Position" aria-valuemin=0 aria-valuemax=1432 aria-valuenow=60
aria-valuetext="1:00 of 23:52"></div></main><script>
const S={get volume(){return +volume.value},get speed(){return +speed.value},get bass(){return +bass.value},light:40,seek:60};
light.addEventListener("keydown",v=>{const d={ArrowRight:5,ArrowUp:5,ArrowLeft:-5,ArrowDown:-5}[v.key];if(!d)return;
S.light=Math.min(100,Math.max(0,S.light+d));light.ariaValueNow=S.light;light.style.left=S.light+"%"});
seek.addEventListener("mousedown",v=>{S.seek=Math.round(v.offsetX/seek.offsetWidth*1432);seek.ariaValueNow=S.seek;
seek.ariaValueText=Math.floor(S.seek/60)+":"+String(S.seek%60).padStart(2,"0")+" of 23:52"})</script>"""


def _page(title: str, body: str) -> str:
    from .pages import page

    return page(title, body)


def game(path: str, query: dict) -> str:
    return _page("Five Letters", GAME % {"1": "crisp", "2": "money", "3": "plant"}[path[1:]])


def form(path: str, query: dict) -> str:
    return _page("Workshop details", FORM)


def cabins(path: str, query: dict) -> str:
    if path == "/":
        links = "".join(f"<p><a href='/{i}'>{e(n)}</a></p>" for i, (n, _, _) in enumerate(CABINS))
        return _page("Lake Cabins", f"<main><h1>Lake Cabins</h1><p>Four cabins by the lake.</p>{links}</main>")
    name, price, has = CABINS[int(path[1:])]
    return _page(f"{name} - Lake Cabins", f"<header><a href='/'>All cabins</a></header><main><h1>{e(name)}</h1>"
                 f"<p>It has {has}.</p><p>{price} euros a night</p></main>")


def maze(path: str, query: dict) -> str:
    """Pages without an end, for a request that can't be done."""
    n = int(path[1:] or 0)
    links = "".join(f"<p><a href='/{n * 3 + i}'>Archive {n * 3 + i}</a></p>" for i in (1, 2, 3))
    return _page(f"Archive {n}", f"<main><h1>Archive {n}</h1><p>Old papers, box {n}.</p>{links}</main>")


def sliders(path: str, query: dict) -> str:
    return _page("Player", SLIDERS)


LONG_SITES = {"letters.test": game, "workshop.test": form, "cabins.test": cabins, "archive.test": maze, "player.test": sliders}
