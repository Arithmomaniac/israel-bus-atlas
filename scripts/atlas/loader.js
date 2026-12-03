"use strict";
// One page for every map. Its query names the city, as in ?city=karmiel&style=chicago, then the
// layout and the selection (see map.js); the page loads that city's data file, by script tag so
// it works from the file system, and draws it.
(() => {
  const $=id=>document.getElementById(id), config=JSON.parse($("atlas-config").textContent);
  const query=new URLSearchParams(location.search);
  const city=config.cities.find(x=>x.slug===query.get("city")) || config.cities.find(x=>x.slug===config.city);
  for(const x of config.cities) $("city").append(new Option(`${x.he} · ${x.en}`,x.slug,x===city,x===city));
  // map.js chooses the preset, or custom for any other layout, and switches between them in place.
  for(const x of config.presets) $("style").append(new Option(`${x.he} · ${x.en}`,x.slug));
  $("style").append(Object.assign(new Option("מותאם · Custom","custom"),{hidden:true}));
  // Another city starts afresh in the same layout.
  $("city").onchange=()=>{
    const now=new URLSearchParams(location.search), q=new URLSearchParams({city:$("city").value});
    for(const key of ["style","s","e","grid"]) if(now.has(key)) q.set(key,now.get(key));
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
    startAtlas(page.data,{grid:maps.grid,preset:config.preset});
  };
  data.onerror=()=>{
    const note=Object.assign(document.createElement("p"),{className:"missing"});
    note.append(`מפה זו עוד לא נבנתה · This map has not been built yet: `,
      Object.assign(document.createElement("code"),{textContent:`uv run python -m scripts.render_map --city ${city.slug}`}));
    $("map-panel").prepend(note);
  };
  document.head.append(data);
})();
