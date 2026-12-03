"use strict";
// One page for every map. Its query names the city and style, as in ?city=karmiel&style=chicago,
// then the selection (see map.js); the page loads that map's data file, by script tag so it works
// from the file system, and draws it. Another style of the same city is drawn over the map
// already up, which stays in view, with a spinner if the file is slow, until the new one is ready.
(() => {
  const $=id=>document.getElementById(id), config=JSON.parse($("atlas-config").textContent);
  const query=new URLSearchParams(location.search);
  const pick=(list,key,fallback,q=query)=>list.find(x=>x.slug===q.get(key)) || list.find(x=>x.slug===fallback);
  const city=pick(config.cities,"city",config.city), style=pick(config.styles,"style",config.style);
  for(const [id,list,chosen] of [["city",config.cities,city],["style",config.styles,style]])
    for(const x of list) $(id).append(new Option(`${x.he} · ${x.en}`,x.slug,x===chosen,x===chosen));
  let atlas, drawn, shown=style.slug, attempt=0, timer;
  const pages={};
  const go=q=>{q.set("city",$("city").value);q.set("style",$("style").value);location.search="?"+q;};
  // Another city starts afresh; another style of the same city keeps the selection.
  $("city").onchange=()=>go(new URLSearchParams());
  $("style").onchange=()=>atlas ? choose($("style").value) : go(new URLSearchParams(location.search));
  // Back and forward between styles of this city redraw in place too, with the selection each was
  // left with; anything else loads the page afresh.
  addEventListener("popstate",()=>{
    const q=new URLSearchParams(location.search);
    if(!atlas || pick(config.cities,"city",config.city,q)!==city) return location.reload();
    const slug=pick(config.styles,"style",config.style,q).slug;
    $("style").value=slug; atlas.recall(q); choose(slug,true);
  });
  const say=(text,failed)=>{
    $("busy").hidden=!text; $("busy").classList.toggle("failed",!!failed);
    $("busy").lastElementChild.textContent=text;
  };
  const load=slug=>new Promise((resolve,reject)=>{
    document.head.append(Object.assign(document.createElement("script"),
      {src:config.maps[city.slug][slug],onload:()=>resolve(window.atlasPage),onerror:reject}));
  });
  // Names `slug` in the address, keeping the selection map.js has put there.
  const mark=(slug,how)=>{
    const q=new URLSearchParams(location.search);
    q.set("city",city.slug); q.set("style",slug);
    history[how](null,"","?"+q+location.hash);
  };
  // `back` is a move through history, whose entry already names the style; one that cannot be
  // drawn in place loads the page afresh.
  async function choose(slug,back) {
    const mine=++attempt;
    clearTimeout(timer);
    if(slug===shown) return say("");
    timer=setTimeout(()=>say("טוען · Loading"),150);
    let page=pages[slug];
    try { page||=pages[slug]=await load(slug); } catch { page=null; }
    if(mine!==attempt) return;
    clearTimeout(timer);
    if(!page && back) return location.reload();
    if(!page) {
      $("style").value=shown; mark(shown,"replaceState");
      say("המפה לא נטענה · Could not load that style",true);
      timer=setTimeout(()=>say(""),4000);
      return;
    }
    if(page.svg!==drawn.svg || page.css!==drawn.css || !atlas.restyle(page.data))
      return back ? location.reload() : go(new URLSearchParams(location.search));
    shown=slug; say("");
    if(!back) mark(slug,"pushState");
  }
  document.title=`${city.he} · ${city.en} bus atlas`;
  $("mark").textContent=city.he[0]; $("city-he").textContent=city.he; $("city-en").textContent=city.en;
  load(style.slug).then(page=>{
    document.head.append(Object.assign(document.createElement("style"),{textContent:page.css}));
    $("map-panel").insertAdjacentHTML("afterbegin",page.svg);
    pages[style.slug]=drawn=page;
    atlas=startAtlas(page.data);
  },()=>{
    const note=Object.assign(document.createElement("p"),{className:"missing"});
    note.append(`מפה זו עוד לא נבנתה · This map has not been built yet: `,
      Object.assign(document.createElement("code"),{textContent:`uv run python -m scripts.render_map --city ${city.slug} --style ${style.slug}`}));
    $("map-panel").prepend(note);
  });
})();
