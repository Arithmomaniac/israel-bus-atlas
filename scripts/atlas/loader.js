"use strict";
// One page for every map. The city pack holds its presets and blendable layouts;
// the grid pack is loaded only when needed, including when opened from the file system.
(() => {
  const $=id=>document.getElementById(id), config=JSON.parse($("atlas-config").textContent);
  const query=new URLSearchParams(location.search);
  const city=config.cities.find(x=>x.slug===query.get("city")) || config.cities.find(x=>x.slug===config.city);
  for(const x of config.cities) $("city").append(new Option(`${x.he} · ${x.en}`,x.slug,x===city,x===city));
  for(const x of config.presets) $("style").append(new Option(`${x.he} · ${x.en}`,x.slug));
  $("style").append(Object.assign(new Option("מותאם · Custom","custom"),{hidden:true}));
  $("city").onchange=()=>{
    const now=new URLSearchParams(location.search), q=new URLSearchParams({city:$("city").value});
    for(const key of ["style","s","e","grid","align","stops"]) if(now.has(key)) q.set(key,now.get(key));
    location.search="?"+q;
  };
  document.title=`${city.he} · ${city.en} bus atlas`;
  $("mark").textContent=city.he[0]; $("city-he").textContent=city.he; $("city-en").textContent=city.en;
  const maps=config.maps[city.slug], data=document.createElement("script");
  data.src=maps.map;
  data.onload=()=>{
    const page=window.atlasPage;
    document.head.append(Object.assign(document.createElement("style"),{textContent:page.css}));
    $("map-panel").insertAdjacentHTML("afterbegin",page.svg);
    startAtlas(page.data,{grid:maps.grid,align:maps.align||0,preset:config.preset});
  };
  data.onerror=()=>{
    const note=Object.assign(document.createElement("p"),{className:"missing"});
    note.append(`מפה זו עוד לא נבנתה · This map has not been built yet: `,
      Object.assign(document.createElement("code"),{textContent:`uv run python -m scripts.render_map --city ${city.slug}`}));
    $("map-panel").prepend(note);
  };
  document.head.append(data);
})();
