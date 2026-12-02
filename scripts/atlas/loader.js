"use strict";
// One page for every map. Its query names the city and style, as in ?city=karmiel&style=chicago,
// then the selection (see map.js); the page loads that map's data file, by script tag so it works
// from the file system, and draws it.
(() => {
  const $=id=>document.getElementById(id), config=JSON.parse($("atlas-config").textContent);
  const query=new URLSearchParams(location.search);
  const pick=(list,key,fallback)=>list.find(x=>x.slug===query.get(key)) || list.find(x=>x.slug===fallback);
  const city=pick(config.cities,"city",config.city), style=pick(config.styles,"style",config.style);
  for(const [id,list,chosen] of [["city",config.cities,city],["style",config.styles,style]])
    for(const x of list) $(id).append(new Option(`${x.he} · ${x.en}`,x.slug,x===chosen,x===chosen));
  const go=q=>{q.set("city",$("city").value);q.set("style",$("style").value);location.search="?"+q;};
  // Another city starts afresh; another style of the same city keeps the selection.
  $("city").onchange=()=>go(new URLSearchParams());
  $("style").onchange=()=>go(new URLSearchParams(location.search));
  document.title=`${city.he} · ${city.en} bus atlas`;
  $("mark").textContent=city.he[0]; $("city-he").textContent=city.he; $("city-en").textContent=city.en;
  const data=document.createElement("script");
  data.src=config.maps[city.slug][style.slug];
  data.onload=()=>{
    const page=window.atlasPage;
    document.head.append(Object.assign(document.createElement("style"),{textContent:page.css}));
    $("map-panel").insertAdjacentHTML("afterbegin",page.svg);
    startAtlas(page.data);
  };
  data.onerror=()=>{
    const note=Object.assign(document.createElement("p"),{className:"missing"});
    note.append(`מפה זו עוד לא נבנתה · This map has not been built yet: `,
      Object.assign(document.createElement("code"),{textContent:`uv run python -m scripts.render_map --city ${city.slug} --style ${style.slug}`}));
    $("map-panel").prepend(note);
  };
  document.head.append(data);
})();
