// Report IT map pins. A pin marks WHERE A PROBLEM IS. Nothing here tracks people or vehicles:
// "Use my location" asks the browser once, only when the resident taps it, and only to place the pin.
//
// Two kinds of map, same three modes:
//   * SITE PLAN (default, works with no internet): a drawing of the subdivision (data-plan-src, sized
//     data-plan-w x data-plan-h meters, centred on data-lat/data-lng). Tap to pin; zoom buttons; drag to pan.
//   * ONLINE MAP (data-source="osm"): Leaflet + OpenStreetMap tiles. Falls back to the site plan if it can't load.
// <div data-map="pick|view|multi" data-lat data-lng data-zoom data-radius ...>
//   pick : resident chooses a spot; writes the form's lat/lng inputs; fires "pinchange" on the form
//   view : shows one pin (data-pin-lat, data-pin-lng, data-sev)
//   multi: pins from a <script type="application/json" id="..."> named by data-pins
(function () {
  'use strict';

  var TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  var ATTRIB = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

  function num(v, d) { var n = parseFloat(v); return isNaN(n) ? d : n; }

  function offline(el) {
    el.classList.add('map-off');
    el.textContent = el.getAttribute('data-offline') ||
      'The map could not load (it needs an internet connection). You can still describe the location in words.';
  }

  function pinIcon(sev) {
    return L.divIcon({ className: 'pin pin-' + (sev || 'x'), html: '<span></span>', iconSize: [26, 26], iconAnchor: [13, 26] });
  }

  function baseMap(el) {
    var center = [num(el.dataset.lat, 10.2447), num(el.dataset.lng, 123.7964)];
    var map = L.map(el, { scrollWheelZoom: false, zoomControl: true, attributionControl: true })
      .setView(center, parseInt(el.dataset.zoom || '17', 10));
    L.tileLayer(TILES, { maxZoom: 19, attribution: ATTRIB }).addTo(map);
    return { map: map, center: L.latLng(center) };
  }

  function setupView(el) {
    var m = baseMap(el);
    var p = L.latLng(num(el.dataset.pinLat), num(el.dataset.pinLng));
    L.marker(p, { icon: pinIcon(el.dataset.sev), keyboard: false, title: 'Reported problem location' }).addTo(m.map);
    m.map.setView(p, 18);
  }

  function setupMulti(el) {
    var m = baseMap(el);
    var src = document.getElementById(el.dataset.pins);
    var pins = [];
    try { pins = JSON.parse(src ? src.textContent : '[]'); } catch (e) { pins = []; }
    var bounds = [];
    pins.forEach(function (p) {
      var box = document.createElement('div');
      var a = document.createElement('a');
      a.href = p.url; a.textContent = p.label;
      box.appendChild(a);
      L.marker([p.lat, p.lng], { icon: pinIcon(p.sev), title: p.label }).bindPopup(box).addTo(m.map);
      bounds.push([p.lat, p.lng]);
    });
    if (bounds.length > 1) { m.map.fitBounds(bounds, { padding: [30, 30], maxZoom: 18 }); }
    else if (bounds.length === 1) { m.map.setView(bounds[0], 18); }
  }

  function setupPick(el) {
    var m = baseMap(el);
    var form = el.closest('form');
    var latIn = form.querySelector('input[name="lat"]');
    var lngIn = form.querySelector('input[name="lng"]');
    var radius = num(el.dataset.radius, 1500);
    var tools = document.querySelector('[data-map-for="' + el.id + '"]');
    var status = tools && tools.querySelector('[data-map-status]');
    var marker = null;

    L.circle(m.center, { radius: radius, color: '#c9974a', weight: 1, dashArray: '6 6', fill: false, interactive: false }).addTo(m.map);

    function say(text, bad) {
      if (!status) { return; }
      status.textContent = text;
      status.classList.toggle('bad', !!bad);
    }
    function changed() { form.dispatchEvent(new CustomEvent('pinchange', { bubbles: true })); }
    function clear() {
      if (marker) { m.map.removeLayer(marker); marker = null; }
      latIn.value = ''; lngIn.value = '';
      say('No pin yet. Tap the map where the problem is.');
      changed();
    }
    function place(latlng, pan) {
      if (m.map.distance(m.center, latlng) > radius) {
        say('That spot is outside the subdivision. Tap inside the dashed circle.', true);
        return;
      }
      if (!marker) {
        marker = L.marker(latlng, { icon: pinIcon('pick'), draggable: true, autoPan: true, title: 'Problem location' }).addTo(m.map);
        marker.on('dragend', function () { place(marker.getLatLng(), false); });
      } else {
        marker.setLatLng(latlng);
      }
      latIn.value = latlng.lat.toFixed(6);
      lngIn.value = latlng.lng.toFixed(6);
      if (pan) { m.map.setView(latlng, Math.max(m.map.getZoom(), 18)); }
      say('Pinned. Drag the pin or tap again to adjust.');
      changed();
    }

    if (latIn.value && lngIn.value) { place(L.latLng(num(latIn.value), num(lngIn.value)), true); }
    else { say('No pin yet. Tap the map where the problem is.'); }
    m.map.on('click', function (e) { place(e.latlng, false); });

    if (tools) {
      var clearBtn = tools.querySelector('[data-map-clear]');
      if (clearBtn) { clearBtn.addEventListener('click', clear); }
      var locBtn = tools.querySelector('[data-map-locate]');
      if (locBtn) {
        if (!navigator.geolocation) { locBtn.hidden = true; }
        locBtn.addEventListener('click', function () {
          say('Finding where you are…');
          navigator.geolocation.getCurrentPosition(function (pos) {
            place(L.latLng(pos.coords.latitude, pos.coords.longitude), true);
          }, function () {
            say('Could not get your location. Tap the map instead.', true);
          }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
        });
      }
    }
    // Leaflet needs a size recalculation if the map was laid out while hidden or resized (phones rotating)
    window.addEventListener('resize', function () { m.map.invalidateSize(); });
  }

  // ---------------------------------------------------------------------------------------------
  // SITE PLAN MAP (offline). Plan units are meters; north is up.
  //   x east of the plan's left edge, y south of its top edge; centre = (data-lat, data-lng).
  // ---------------------------------------------------------------------------------------------
  var M_PER_DEG = 111320;
  function planGeo(el) {
    var lat0 = num(el.dataset.lat, 10.2447), lng0 = num(el.dataset.lng, 123.7964);
    var W = num(el.dataset.planW, 900), H = num(el.dataset.planH, 600);
    var mLng = M_PER_DEG * Math.cos(lat0 * Math.PI / 180);
    return {
      W: W, H: H,
      toLatLng: function (x, y) { return { lat: lat0 - (y - H / 2) / M_PER_DEG, lng: lng0 + (x - W / 2) / mLng }; },
      toXY: function (lat, lng) { return { x: W / 2 + (lng - lng0) * mLng, y: H / 2 - (lat - lat0) * M_PER_DEG }; }
    };
  }

  function makePin(sev, title) {
    var p = document.createElement('span');
    p.className = 'plan-pin pin pin-' + (sev || 'x');
    p.setAttribute('role', 'img');
    p.setAttribute('aria-label', title || 'Pinned location');
    p.appendChild(document.createElement('span'));
    return p;
  }

  function setupPlan(el, mode) {
    var geo = planGeo(el);
    el.classList.add('plan-map');
    el.style.aspectRatio = geo.W + ' / ' + geo.H;
    el.style.height = 'auto';
    var stage = document.createElement('div'); stage.className = 'plan-stage';
    var img = document.createElement('img');
    img.src = el.dataset.planSrc; img.alt = 'Site plan of the subdivision'; img.draggable = false;
    stage.appendChild(img);
    el.appendChild(stage);

    // zoom + pan --------------------------------------------------------------
    var view = { s: 1, x: 0, y: 0 };
    var MAX = 5;
    function clamp() {
      var w = el.clientWidth, h = el.clientHeight;
      view.x = Math.min(0, Math.max(w - w * view.s, view.x));
      view.y = Math.min(0, Math.max(h - h * view.s, view.y));
    }
    function apply() {
      clamp();
      stage.style.transform = 'translate(' + view.x + 'px,' + view.y + 'px) scale(' + view.s + ')';
      stage.style.setProperty('--inv', String(1 / view.s));   // pins keep their size while zooming
    }
    function zoomAt(factor, cx, cy) {   // cx, cy: point in the box to keep still
      var ns = Math.min(MAX, Math.max(1, view.s * factor));
      var k = ns / view.s;
      view.x = cx - (cx - view.x) * k; view.y = cy - (cy - view.y) * k; view.s = ns;
      apply();
    }
    function centerOn(x, y, s) {        // x, y in plan meters
      view.s = s;
      view.x = el.clientWidth / 2 - (x / geo.W) * el.clientWidth * s;
      view.y = el.clientHeight / 2 - (y / geo.H) * el.clientHeight * s;
      apply();
    }
    var tools = document.createElement('div');
    tools.className = 'plan-zoom';
    [['+', 'Zoom in', function () { zoomAt(1.6, el.clientWidth / 2, el.clientHeight / 2); }],
     ['−', 'Zoom out', function () { zoomAt(1 / 1.6, el.clientWidth / 2, el.clientHeight / 2); }],
     ['⤢', 'Show the whole plan', function () { view = { s: 1, x: 0, y: 0 }; apply(); }]].forEach(function (b) {
      var btn = document.createElement('button');
      btn.type = 'button'; btn.textContent = b[0]; btn.title = b[1]; btn.setAttribute('aria-label', b[1]);
      btn.addEventListener('click', function (e) { e.stopPropagation(); b[2](); });
      tools.appendChild(btn);
    });
    el.appendChild(tools);
    var note = document.createElement('span');
    note.className = 'plan-note'; note.textContent = 'Site plan · drag to move, use + / − to zoom';
    el.appendChild(note);

    var drag = null, moved = false;
    el.addEventListener('pointerdown', function (e) {
      if (e.target.closest('.plan-zoom') || e.target.closest('.plan-pop')) { return; }
      drag = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }; moved = false;
    });
    window.addEventListener('pointermove', function (e) {
      if (!drag) { return; }
      var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 5) { moved = true; }
      if (moved && view.s > 1) { view.x = drag.vx + dx; view.y = drag.vy + dy; apply(); el.classList.add('dragging'); }
    });
    window.addEventListener('pointerup', function () { drag = null; el.classList.remove('dragging'); });
    el.addEventListener('dblclick', function (e) {
      var r = el.getBoundingClientRect(); zoomAt(1.6, e.clientX - r.left, e.clientY - r.top);
    });
    window.addEventListener('resize', apply);

    function placeAt(pin, x, y) {   // x, y in plan meters -> % of the plan
      pin.style.left = (x / geo.W * 100) + '%';
      pin.style.top = (y / geo.H * 100) + '%';
    }
    function inside(x, y) { return x >= 0 && y >= 0 && x <= geo.W && y <= geo.H; }

    if (mode === 'view') {
      var p = geo.toXY(num(el.dataset.pinLat), num(el.dataset.pinLng));
      if (inside(p.x, p.y)) {
        var pin = makePin(el.dataset.sev, 'Reported problem location');
        placeAt(pin, p.x, p.y); stage.appendChild(pin);
        img.addEventListener('load', function () { centerOn(p.x, p.y, 2.2); });
        if (img.complete) { centerOn(p.x, p.y, 2.2); }
      } else {
        note.textContent = 'This pin is outside the site plan.';
      }
      return;
    }

    if (mode === 'multi') {
      var src = document.getElementById(el.dataset.pins), pins = [];
      try { pins = JSON.parse(src ? src.textContent : '[]'); } catch (e2) { pins = []; }
      var pop = null;
      pins.forEach(function (d) {
        var q = geo.toXY(d.lat, d.lng);
        if (!inside(q.x, q.y)) { return; }
        var mk = makePin(d.sev, d.label);
        mk.tabIndex = 0;
        placeAt(mk, q.x, q.y); stage.appendChild(mk);
        function open(ev) {
          ev.stopPropagation();
          if (pop) { pop.remove(); }
          pop = document.createElement('div'); pop.className = 'plan-pop';
          var a = document.createElement('a'); a.href = d.url; a.textContent = d.label;
          pop.appendChild(a);
          placeAt(pop, q.x, q.y); stage.appendChild(pop);
        }
        mk.addEventListener('click', open);
        mk.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { open(ev); } });
      });
      el.addEventListener('click', function (ev) { if (pop && !ev.target.closest('.plan-pop')) { pop.remove(); pop = null; } });
      return;
    }

    // pick ------------------------------------------------------------------------
    var form = el.closest('form');
    var latIn = form.querySelector('input[name="lat"]'), lngIn = form.querySelector('input[name="lng"]');
    var bar = document.querySelector('[data-map-for="' + el.id + '"]');
    var status = bar && bar.querySelector('[data-map-status]');
    var locate = bar && bar.querySelector('[data-map-locate]');
    if (locate) { locate.hidden = true; }      // GPS doesn't line up with a drawn plan
    var marker = null;
    function say(text, bad) { if (status) { status.textContent = text; status.classList.toggle('bad', !!bad); } }
    function changed() { form.dispatchEvent(new CustomEvent('pinchange', { bubbles: true })); }
    function set(x, y) {
      if (!inside(x, y)) { say('Tap inside the site plan.', true); return; }
      if (!marker) { marker = makePin('pick', 'Problem location'); stage.appendChild(marker); }
      placeAt(marker, x, y);
      var ll = geo.toLatLng(x, y);
      latIn.value = ll.lat.toFixed(6); lngIn.value = ll.lng.toFixed(6);
      say('Pinned. Tap again to move the pin.');
      changed();
    }
    el.addEventListener('click', function (e) {
      if (moved || e.target.closest('.plan-zoom')) { return; }
      var r = img.getBoundingClientRect();
      set((e.clientX - r.left) / r.width * geo.W, (e.clientY - r.top) / r.height * geo.H);
    });
    if (bar) {
      var clr = bar.querySelector('[data-map-clear]');
      if (clr) {
        clr.addEventListener('click', function () {
          if (marker) { marker.remove(); marker = null; }
          latIn.value = ''; lngIn.value = ''; say('No pin yet. Tap the plan where the problem is.'); changed();
        });
      }
    }
    if (latIn.value && lngIn.value) {
      var o = geo.toXY(num(latIn.value), num(lngIn.value));
      if (inside(o.x, o.y)) { marker = makePin('pick', 'Problem location'); placeAt(marker, o.x, o.y); stage.appendChild(marker); say('Pinned. Tap again to move the pin.'); }
    } else {
      say('No pin yet. Tap the plan where the problem is.');
    }
  }

  // "Someone may have reported this already": list open reports pinned nearby, with a Follow button.
  function setupNearby(form) {
    var box = form.querySelector('[data-nearby]');
    if (!box) { return; }
    var list = box.querySelector('ul');
    var anyway = form.querySelector('[data-submit-anyway]');
    var csrf = document.querySelector('meta[name="csrf"]').content;
    var timer = null;

    function render(items) {
      list.textContent = '';
      box.hidden = !items.length;
      if (anyway) { anyway.hidden = !items.length; }
      items.forEach(function (i) {
        var li = document.createElement('li');
        var text = document.createElement('span');
        var b = document.createElement('b');
        b.textContent = '#' + i.id + ' ' + i.category;
        text.appendChild(b);
        text.appendChild(document.createTextNode(' · about ' + i.distance + ' m away · ' + i.stage + ' · filed ' + i.filed +
          (i.followers ? ' · ' + i.followers + ' neighbor(s) following' : '')));
        if (i.location) {
          var small = document.createElement('small');
          small.textContent = i.location;
          text.appendChild(document.createElement('br'));
          text.appendChild(small);
        }
        li.appendChild(text);
        if (i.mine) {
          var a = document.createElement('a');
          a.href = '/resident/reports/' + i.id; a.className = 'btn btn-small'; a.textContent = 'Your report';
          li.appendChild(a);
        } else {
          var f = document.createElement('form');
          f.method = 'post'; f.action = '/resident/reports/' + i.id + '/follow';
          var t = document.createElement('input');
          t.type = 'hidden'; t.name = 'csrf_token'; t.value = csrf;
          var btn = document.createElement('button');
          btn.className = 'btn btn-small btn-primary'; btn.textContent = 'Same problem: follow it';
          f.appendChild(t); f.appendChild(btn);
          li.appendChild(f);
        }
        list.appendChild(li);
      });
    }
    function check() {
      var lat = form.querySelector('input[name="lat"]').value;
      var lng = form.querySelector('input[name="lng"]').value;
      var cat = form.querySelector('[name="category"]').value;
      if (!lat || !lng) { render([]); return; }
      var url = form.getAttribute('data-nearby-url') + '?lat=' + encodeURIComponent(lat) + '&lng=' + encodeURIComponent(lng) +
        '&category=' + encodeURIComponent(cat);
      fetch(url, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
        .then(function (r) { return r.ok ? r.json() : { items: [] }; })
        .then(function (d) { render(d.items || []); })
        .catch(function () {});
    }
    function soon() { clearTimeout(timer); timer = setTimeout(check, 350); }
    form.addEventListener('pinchange', soon);
    var cat = form.querySelector('[name="category"]');
    if (cat) { cat.addEventListener('change', soon); }
  }

  function init() {
    document.querySelectorAll('[data-map]').forEach(function (el) {
      var mode = el.getAttribute('data-map');
      var online = el.getAttribute('data-source') === 'osm' && window.L;
      try {
        if (online) {
          if (mode === 'pick') { setupPick(el); } else if (mode === 'multi') { setupMulti(el); } else { setupView(el); }
        } else if (el.getAttribute('data-plan-src')) {
          setupPlan(el, mode);              // the site plan: no internet needed
        } else {
          offline(el);
        }
      } catch (e) {
        if (el.getAttribute('data-plan-src')) { el.textContent = ''; setupPlan(el, mode); } else { offline(el); }
      }
    });
    document.querySelectorAll('form[data-nearby-url]').forEach(setupNearby);
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', init); } else { init(); }
})();
