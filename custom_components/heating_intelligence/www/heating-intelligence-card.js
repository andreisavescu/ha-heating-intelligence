class HeatingIntelligenceCard extends HTMLElement {
  setConfig(config) {
    this._config = { entity: "sensor.heating_intelligence_overview", title: "Heating Intelligence", ...config };
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    if (!this._focusHandlerInstalled) {
      this.shadowRoot.addEventListener("focusout", () => queueMicrotask(() => {
        if (this._pendingRender && !this.shadowRoot.activeElement?.matches("select, .info-button")) { this._pendingRender = false; this._render(); }
      }));
      this._focusHandlerInstalled = true;
    }
    this._render();
  }
  set hass(hass) {
    this._hass = hass;
    const source = hass?.states?.[this._config?.entity];
    const sourceUpdatedAt = source?.last_updated || source?.last_changed || null;
    if (!this._dashboardData || sourceUpdatedAt !== this._dashboardSourceUpdatedAt) {
      this._dashboardSourceUpdatedAt = sourceUpdatedAt;
      this._requestDashboardData();
    }
    if (this.shadowRoot?.activeElement?.matches("select, .info-button")) { this._pendingRender = true; return; }
    this._render();
  }
  _requestDashboardData() {
    if (!this._hass?.callWS || !this._config?.entity || this._dashboardRequestPending) return;
    const now = Date.now();
    if (this._dashboardData && now - (this._dashboardLastRequestAt || 0) < 10000) return;
    this._dashboardRequestPending = true;
    this._dashboardLastRequestAt = now;
    this._hass.callWS({
      type: "heating_intelligence/get_dashboard_data",
      entity_id: this._config.entity
    }).then(data => {
      this._dashboardData = data;
      this._dashboardDataError = null;
      this._render();
    }).catch(error => {
      this._dashboardDataError = error;
      console.warn("Heating Intelligence could not load live dashboard data", error);
    }).finally(() => {
      this._dashboardRequestPending = false;
    });
  }
  getCardSize() { return 7; }
  _fmt(value, unit = "°C", digits = 1) {
    return value === null || value === undefined || value === "" ? "—" : `${Number(value).toFixed(digits)} ${unit}`;
  }
  _normalizeEntityName(value) {
    return String(value ?? "").normalize("NFKD").replace(/[\\u0300-\\u036f]/g, "")
      .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }
  _entityValue(friendlyName, value, aliases = []) {
    const states = this._hass?.states || {};
    const candidates = [friendlyName, ...aliases].map(name => this._normalizeEntityName(name)).filter(Boolean);
    const entries = Object.entries(states);
    let entity = entries.find(([, state]) => candidates.includes(this._normalizeEntityName(state?.attributes?.friendly_name)));
    if (!entity) {
      entity = entries.find(([entityId, state]) => {
        const idName = this._normalizeEntityName(entityId.split(".").slice(1).join(" "));
        const friendly = this._normalizeEntityName(state?.attributes?.friendly_name);
        return candidates.some(candidate => candidate === idName || candidate === friendly);
      });
    }
    if (!entity) return `<strong>${value}</strong>`;
    return `<strong class="entity-value" role="button" tabindex="0" data-entity-id="${this._esc(entity[0])}" title="Open entity details" aria-label="Open ${this._esc(entity[1]?.attributes?.friendly_name || entity[0])} details">${value}</strong>`;
  }
  _entityStateByName(friendlyName) {
    const target = this._normalizeEntityName(friendlyName);
    const entries = Object.entries(this._hass?.states || {});
    // Prefer the displayed friendly name, then fall back to the entity ID.
    // HA may prefix entity IDs with the integration name even when the
    // friendly name is room-scoped.
    const friendlyMatch = entries.find(([, state]) =>
      this._normalizeEntityName(state?.attributes?.friendly_name) === target
    );
    if (friendlyMatch) return friendlyMatch[1];
    return entries.find(([entityId, state]) => {
      const idName = this._normalizeEntityName(entityId.split(".").slice(1).join(" "));
      const friendly = this._normalizeEntityName(state?.attributes?.friendly_name);
      return idName === target || idName.endsWith(" " + target)
        || friendly.endsWith(" " + target);
    })?.[1] || null;
  }
  _roomBoundaryPanel(room) {
    const total = this._entityStateByName(room.name + " Known Boundary Heat Flow");
    const raw = total && !["unknown", "unavailable"].includes(total.state) ? Number(total.state) : NaN;
    if (!Number.isFinite(raw)) {
      return `<div class="simple-room-boundary"><strong class="simple-boundary-unavailable">Heat flow: —</strong></div>`;
    }
    const isLoss = raw >= 0;
    const label = isLoss ? "Heat loss" : "Heat gain";
    const value = this._fmt(Math.abs(raw), "W", 0);
    return `<div class="simple-room-boundary"><strong class="${isLoss ? "simple-heat-loss" : "simple-heat-gain"}">${label}: ${value}</strong></div>`;
  }
  _houseBoundaryPanel(rooms) {
    const definitions = [["Outdoor", "Outdoor Surface Heat Flow"], ["Attic", "Attic Surface Heat Flow"], ["Ground", "Ground Surface Heat Flow"], ["Known boundary total", "Known Boundary Heat Flow"]];
    const rows = definitions.map(([label, suffix]) => {
      const found = (rooms || []).map(room => this._entityStateByName(room.name + " " + suffix)).filter(Boolean);
      if (!found.length) return "";
      const valid = found.map(state => Number(state.state)).filter(Number.isFinite);
      const total = valid.reduce((sum, value) => sum + value, 0);
      const partial = suffix === "Known Boundary Heat Flow" && found.some(state => state.attributes?.is_complete !== true);
      return `<div class="metric"><span>${label}</span><strong>${valid.length ? this._fmt(total, "W", 1) : "Unavailable"}</strong><small class="subtle">${valid.length}/${found.length} rooms with readings${partial ? " · some rooms incomplete" : ""}</small></div>`;
    }).join("");
    const returnState = this._entityStateByName("Estimated Water Return Temperature");
    const returnValue = returnState && Number.isFinite(Number(returnState.state)) ? this._fmt(Number(returnState.state), "°C", 2) : "Unavailable";
    const returnStatus = returnState?.attributes?.status || "Waiting for active heat and flow";
    return `<div class="overview">${rows}<div class="metric"><span>Estimated UFH return temperature</span><strong>${returnValue}</strong><small class="subtle">${this._esc(String(returnStatus).replaceAll("_", " "))} · estimate, not a measured return sensor</small></div></div><div class="subtle">House totals sum available room estimates only. Coverage is shown so partial data is not mistaken for a complete building balance.</div>`;
  }
  _duration(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    const mins = Math.round(Number(seconds) / 60);
    const hours = Math.floor(mins / 60);
    return hours ? `${hours}h ${mins % 60}m` : `${mins}m`;
  }
  _esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" })[c]);
  }
  _info(label, description) {
    return `<button type="button" class="info-button" aria-label="About ${this._esc(label)}" aria-expanded="false" data-info-key="${this._esc(label)}" data-info="${this._esc(description)}">i</button>`;
  }
  _metricHelp(label) {
    const help = {
      "Gas energy per degree day":"Daily gas energy divided by heating degree days. HDD = max(0, 18°C − daily mean outdoor temperature). Lower values can indicate less gas for comparable outdoor heating demand, but solar gains, occupancy, indoor setpoint and thermal storage also affect it. This is a daily comparison indicator, not boiler efficiency.",
      "Whole-house efficiency":"A group of measured energy and thermal indicators, not one certified efficiency rating. It combines gas use, pump electricity, weather and temperature observations. It does not measure useful heat delivered or boiler combustion efficiency.",
      "Heating degree days":"A weather-demand indicator calculated as max(0, 18°C − average outdoor temperature) for the day. It estimates how far outdoor conditions are below the chosen 18°C base; it is not a measurement of heat delivered.",
      "Indoor–outdoor ΔT":"Difference between the average indoor room temperature and the configured indoor–outdoor temperature-difference sensor. Larger differences generally mean a greater temperature gradient through the building envelope.",
      "Solar radiation average":"Average of the configured solar-radiation sensor observations collected by this integration. Solar gains can reduce heating demand, but sensor orientation, shading and units affect interpretation.",
      "Gas correlation":"Pearson correlation between daily gas energy and the named variable. Values range from −1 to +1; magnitude describes association, not causation. At least three paired days are required and small samples are unstable.",
      "Electricity correlation":"Pearson correlation between daily pump electricity and the named variable. It describes association only, not causation, and requires at least three paired days.",
      "Room efficiency score":"A heuristic 0–100 diagnostic score assembled from available room metrics. It is not a measured heating efficiency, energy rating or physical heat-loss coefficient. Inspect the component contributions before comparing rooms.",
      "Observed heat-loss indicator":"Observed room temperature cooling rate during no-demand periods with closed windows, in °C per hour. It is a temperature-decay indicator, not heat loss in watts or W/K.",
      "Heat retention · per 1°C":"An estimate derived from the observed closed-window cooling rate: hours for the room temperature to fall by 1°C if the observed rate continued. It is not a fixed material property.",
      "Cooling rate · windows closed":"Temperature decrease per hour during periods without heating demand and with the window reported closed. Solar gains, internal gains, ventilation and sensor noise can influence it.",
      "Heating response · +0.5°C":"Average observed time for the room temperature to rise by 0.5°C during a heating-demand period. It depends on starting conditions and concurrent heat gains/losses.",
      "Pump synchronisation":"Compares observed pump-cycle start times against the configured tolerance. A mismatch is a timing observation, not proof of a pump or control fault.",
      "Demand ↔ pump correlation":"Compares room demand on a floor with that floor's manifold-pump running state. Brief delays and the coordinator sampling interval can create apparent mismatches.",
      "Average confidence":"A heuristic indicator based on recent sample coverage and consistency. It is not a statistical probability that the forecast will be correct.",
      "Weather-normalised gas consumption":"Regression estimate comparing actual gas with gas expected under reference weather conditions. It adjusts for HDD, indoor–outdoor ΔT and solar radiation; it is a comparative index, not a physical heat-loss or boiler-efficiency measurement.",
      "Floor thermal performance":"Area-weighted room observations. Only rooms with configured floor area and valid readings contribute; the coverage percentage is the share of rooms with area configured, not the share of total floor area."
    };
    return help[label] || "This value is calculated from the observations available to Heating Intelligence. It is descriptive and may be unavailable until sufficient valid history has been collected.";
  }
  _demandHeatmap(rooms) {
    const now=Date.now(), dayMs=86400000, start=now-7*dayMs;
    const days=Array.from({length:7},(_,i)=>new Date(start+i*dayMs));
    const cells=rooms.map(room=>{
      const hours=Array(7).fill(0).map(()=>Array(24).fill(0));
      for(const cycle of room.demand_history||[]){
        const a=Date.parse(cycle.start),b=Date.parse(cycle.end);
        if(!Number.isFinite(a)||!Number.isFinite(b)||b<=a)continue;
        const from=Math.max(a,start),to=Math.min(b,now);
        for(let t=from;t<to;){
          const d=new Date(t), day=Math.floor((Date.UTC(d.getFullYear(),d.getMonth(),d.getDate())-Date.UTC(days[0].getFullYear(),days[0].getMonth(),days[0].getDate()))/dayMs);
          const nextHour=new Date(d.getFullYear(),d.getMonth(),d.getDate(),d.getHours()+1).getTime();
          const stop=Math.min(to,nextHour);
          if(day>=0&&day<7)hours[day][d.getHours()]+=Math.max(0,stop-t)/60000;
          t=stop;
        }
      }
      const total=hours.flat().reduce((a,b)=>a+b,0);
      return `<div class="heatmap-room"><strong>${this._esc(room.name)}</strong><div class="heatmap-grid">${hours.map((row,d)=>row.map((minutes,h)=>{const intensity=Math.min(1,minutes/60);return `<span class="heat-cell" style="--heat:${intensity.toFixed(2)}" title="${days[d].toLocaleDateString()} ${String(h).padStart(2,"0")}:00 · ${Math.round(minutes)} min"></span>`;}).join("")).join("")}</div><small>${this._duration(total*60)} demand</small></div>`;
    }).join("");
    return `<div class="heatmap-labels"><span>Day / hour</span><span>00 → 23</span></div>${cells||'<div class="chart-empty">No room history available.</div>'}`;
  }
  _historyComparisons(history) {
    const rows=(history||[]).filter(d=>d.date&&d.date<new Date().toLocaleDateString("en-CA"));
    const sum=(items,key)=>items.reduce((n,d)=>n+(Number(d[key])||0),0);
    const last=rows.slice(-14), current=last.slice(-7), previous=last.slice(0,7);
    const compare=(key)=>{const a=sum(current,key),b=sum(previous,key);return {a,b,delta:b?((a-b)/b*100):null};};
    const gas=compare("gas_kwh"), electric=compare("electricity_kwh"), normal=compare("weather_normalised_gas_kwh");
    const card=(name,v,unit)=>`<div class="metric"><span>${name}</span><strong>${v.delta==null?"Need 14 days":`${v.a.toFixed(1)} vs ${v.b.toFixed(1)} ${unit} · ${v.delta>0?"+":""}${v.delta.toFixed(1)}%`}</strong><small class="subtle">Latest 7 days vs preceding 7 days</small></div>`;
    return `<div class="overview">${card("Gas consumption",gas,"kWh")}${card("Pump electricity",electric,"kWh")}${normal.a&&normal.b?card("Weather-normalised gas",normal,"kWh"):'<div class="metric"><span>Weather-normalised gas</span><strong>Collecting model data</strong><small class="subtle">Available after the weather model has enough complete days.</small></div>'}</div>`;
  }
  _temperatureChart(room, prediction, comfortTarget) {
    const samples = (room.temperature_history || []).filter((item) =>
      item && Number.isFinite(Number(item.temperature)) && Number.isFinite(Date.parse(item.time))
    ).slice(-145);
    if (samples.length < 2) return '<div class="chart-empty">Temperature history is building up. At least two readings are needed.</div>';
    const now = Date.now();
    const start = now - 24 * 3600000;
    const end = now + 12 * 3600000;
    const actual = samples.filter((p) => Date.parse(p.time) >= start).map((p) => ({x: Date.parse(p.time), y: Number(p.temperature)}));
    if (actual.length < 2) return '<div class="chart-empty">Not enough readings from the last 24 hours yet.</div>';
    const future = [];
    if (prediction?.status === "available") {
      const latest = actual[actual.length - 1];
      future.push(latest);
      for (const hours of [1, 3, 6, 12]) {
        const value = prediction[`temperature_${hours}h`];
        if (Number.isFinite(Number(value))) future.push({x: now + hours * 3600000, y: Number(value)});
      }
    }
    const all = [...actual, ...future];
    const minY = Math.min(...all.map(p => p.y), Number(comfortTarget) - 0.8) - 0.35;
    const maxY = Math.max(...all.map(p => p.y), Number(comfortTarget) + 0.8) + 0.35;
    const x = t => 36 + (t - start) / (end - start) * 344;
    const y = v => 116 - (v - minY) / Math.max(0.1, maxY - minY) * 94;
    const line = points => points.map(p => `${x(p.x).toFixed(1)},${y(p.y).toFixed(1)}`).join(" ");
    const targetY = y(Number(comfortTarget));
    const demandBands = actual.map((point, index) => { const sample = samples.find(item => Date.parse(item.time) === point.x); if (!sample?.demand) return ""; const next = actual[index + 1]?.x ?? Math.min(now, point.x + 600000); const left = Math.max(start, point.x), right = Math.min(now, next); return right > left ? `<rect x="${x(left).toFixed(1)}" y="22" width="${Math.max(1, x(right)-x(left)).toFixed(1)}" height="94" class="demand-band"/>` : ""; }).join("");
    const actualLine = line(actual);
    const forecastLine = future.length > 1 ? line(future) : "";
    return `<div class="chart-wrap"><div class="chart-heading"><strong>Room temperature · 24h history + 12h forecast</strong><span>°C</span></div>
      <svg viewBox="0 0 400 146" role="img" aria-label="Room temperature history and forecast">
        <line x1="36" y1="22" x2="380" y2="22" class="chart-grid"/><line x1="36" y1="69" x2="380" y2="69" class="chart-grid"/><line x1="36" y1="116" x2="380" y2="116" class="chart-grid"/>
        ${demandBands}<line x1="36" y1="${targetY.toFixed(1)}" x2="380" y2="${targetY.toFixed(1)}" class="chart-target"/>
        <polyline points="${actualLine}" class="chart-actual"/>
        ${forecastLine ? `<polyline points="${forecastLine}" class="chart-forecast"/>` : ""}
        <text x="3" y="25" class="chart-label">${maxY.toFixed(1)}</text><text x="3" y="72" class="chart-label">${((maxY+minY)/2).toFixed(1)}</text><text x="3" y="119" class="chart-label">${minY.toFixed(1)}</text>
        <text x="36" y="138" class="chart-label">−24h</text><text x="208" y="138" text-anchor="middle" class="chart-label">Now</text><text x="380" y="138" text-anchor="end" class="chart-label">+12h</text>
      </svg><div class="chart-legend"><span><i class="legend-actual"></i>Measured</span><span><i class="legend-forecast"></i>Forecast</span><span><i class="legend-target"></i>Target ${Number(comfortTarget).toFixed(1)}°C</span><span><i class="legend-demand"></i>Heat demand</span></div></div>`;
  }
  _ufhCircuitFlow(hydraulics) {
    const circuits = Object.entries(hydraulics?.circuits || {}).map(([id, circuit]) => ({id, ...circuit}));
    if (!circuits.length) return '<div class="chart-empty">No UFH circuits configured yet.</div>';
    const floors = [
      {id:"ground_floor", label:"Downstairs manifold"},
      {id:"upstairs", label:"Upstairs manifold"}
    ];
    const fmtFlow = value => `${(Number(value) || 0).toFixed(2)} L/min`;
    const floorSections = floors.map(floor => {
      const rows = circuits.filter(c => c.demand_floor === floor.id);
      if (!rows.length) return "";
      const active = rows.filter(c => c.flow_active);
      const totalFlow = active.reduce((sum, c) => sum + (Number(c.active_configured_flow_l_min) || 0), 0);
      
      return `<div class="ufh-floor">
        <div class="pump-head"><strong>${floor.label}</strong><span>${active.length} / ${rows.length} active</span></div>
        <div class="overview">
          <div class="metric"><span>Active flow</span><strong>${fmtFlow(totalFlow)}</strong></div>
          
        </div>
        <div class="pumps">${rows.sort((a,b) => String(a.name).localeCompare(String(b.name))).map(c => {
          const running = Boolean(c.flow_active);
          return `<div class="metric">
            <span>${this._esc(c.name)} · <span class="demand-status ${running ? "active" : ""}">${running ? "Running" : "Stopped"}</span></span>
            <strong>${fmtFlow(c.active_configured_flow_l_min)}</strong><small class="ufh-configured">Configured: ${fmtFlow(c.configured_flow_l_min)}</small>
          </div>`;
        }).join("")}</div>
      </div>`;
    }).join("");
    const activeCount = circuits.filter(c => c.flow_active).length;
    const totalFlow = circuits.reduce((sum, c) => sum + (Number(c.active_configured_flow_l_min) || 0), 0);
    
    return `<div class="overview">
      <div class="metric"><span>Active circuits</span><strong>${activeCount} / ${circuits.length}</strong></div>
      <div class="metric"><span>Total active flow</span><strong>${fmtFlow(totalFlow)}</strong></div>
    </div>${floorSections || '<div class="chart-empty">No floor assignment found for configured circuits.</div>'}
    <div class="subtle">Active flow uses the saved manual flowmeter setting only while the circuit's demand and 180-second pump confirmation are both active. No thermal output is inferred from configured flow alone.</div>`;
  }

  _roomEnergyChart(energy, rooms, title, periodLabel) {
    const entries = Object.entries(energy || {}).map(([id, value]) => ({ id, name: rooms?.[id]?.name || id, value: Number(value) })).filter(item => Number.isFinite(item.value) && item.value > 0).sort((a, b) => b.value - a.value);
    if (!entries.length) return '<div class="chart-empty">No allocated energy recorded for this period yet.</div>';
    const max = Math.max(0.01, ...entries.map(item => item.value));
    const rows = entries.map((item, index) => { const y = 24 + index * 31; const width = 300 * item.value / max; return '<text x="4" y="' + (y + 12) + '" class="chart-label">' + this._esc(item.name) + '</text><rect x="150" y="' + y + '" width="' + width.toFixed(1) + '" height="18" rx="3" class="bar-gas"/><text x="' + (158 + width).toFixed(1) + '" y="' + (y + 13) + '" class="chart-label">' + item.value.toFixed(2) + ' kWh</text>'; }).join('');
    const height = Math.max(65, 24 + entries.length * 31);
    return '<div class="chart-wrap"><div class="chart-heading"><strong>' + this._esc(title) + '</strong><span>' + this._esc(periodLabel) + ' · kWh</span></div><svg viewBox="0 0 520 ' + height + '" role="img" aria-label="' + this._esc(title) + '">' + rows + '</svg></div>';
  }

  _systemTrendChart(samples, rangeHours, fields, title, unit) {
    const cutoff=Date.now()-rangeHours*3600000;
    const rows=(samples||[]).filter(s=>{const t=Date.parse(s.time);return Number.isFinite(t)&&t>=cutoff;});
    if(rows.length<2)return '<div class="chart-empty">System history is collecting; this graph fills over time.</div>';
    const step=Math.max(1,Math.ceil(rows.length/160)), points=rows.filter((_,i)=>i%step===0||i===rows.length-1);
    const vals=points.flatMap(p=>fields.map(f=>Number(p[f.key])).filter(Number.isFinite));
    if(!vals.length)return '<div class="chart-empty">No valid readings for this graph.</div>';
    const min=Math.min(0,...vals),max=Math.max(1,...vals),w=720,h=180;
    const grid=[0,.5,1].map(f=>{const y=164-f*148,v=min+f*(max-min);return '<line x1="34" y1="'+y+'" x2="714" y2="'+y+'" class="chart-grid"/><text x="2" y="'+(y+3)+'" class="chart-label">'+v.toFixed(0)+'</text>';}).join("");
    const lines=fields.map((f,index)=>{const d=points.map((p,i)=>({i,v:Number(p[f.key])})).filter(x=>Number.isFinite(x.v)).map(x=>(x.i===0?"M":"L")+(34+x.i/(points.length-1)*680).toFixed(1)+" "+(164-(x.v-min)/(max-min)*148).toFixed(1)).join(" ");return '<path d="'+d+'" class="system-line line-'+index+'"/>';}).join("");
    const legend=fields.map((f,i)=>'<span><i class="system-legend legend-'+i+'"></i>'+this._esc(f.label)+'</span>').join("");
    return '<div class="chart-wrap"><div class="chart-heading"><strong>'+this._esc(title)+'</strong><span>'+this._esc(unit)+'</span></div><svg viewBox="0 0 '+w+' '+h+'" role="img" aria-label="'+this._esc(title)+'">'+grid+lines+'</svg><div class="chart-legend">'+legend+'</div><div class="chart-axis"><span>'+new Date(Date.parse(points[0].time)).toLocaleString()+'</span><span>'+new Date(Date.parse(points[points.length-1].time)).toLocaleString()+'</span></div></div>';
  }
  _heatFlowSankey(hydraulics, rooms, model = "hydraulic", unit = "W") {
    // Historical Sankeys carry recorded kWh allocations, not live flow state.
    // Do not apply the live-circuit gate to those period totals.
    const historical = unit === "kWh";
    const modulationPower = model.includes("modulation");
    const circuits=Object.entries(hydraulics?.circuits||{}).filter(([,c])=>
      historical || modulationPower
        ? Number(c.estimated_thermal_power_w) > 0
        : c.flow_active && Number(c.active_configured_flow_l_min)>0
    );
    if(!circuits.length)return historical
      ? '<div class="chart-empty">No recorded room energy is available for this period yet.</div>'
      : '<div class="chart-empty">No active UFH heat flow right now. The diagram will populate when a circuit is active.</div>';
    const roomMap=rooms||{};
    const floors=[
      {id:"ground_floor",label:"Downstairs",x:122},
      {id:"upstairs",label:"Upstairs",x:122}
    ];
    const allocations={ground_floor:{},upstairs:{}};
    for(const [,c] of circuits){
      const floor=c.demand_floor;
      if(!allocations[floor])continue;
      const served=(c.served_rooms||[]).filter(id=>roomMap[id]);
      if(!served.length)continue;
      const circuitValue = historical || modulationPower
        ? Number(c.estimated_thermal_power_w) || 0
        : Number(c.active_configured_flow_l_min) || 0;
      const share=circuitValue/served.length;
      for(const id of served)allocations[floor][id]=(allocations[floor][id]||0)+share;
    }
    const floorNodes=floors.map(f=>{
      const roomsForFloor=Object.entries(allocations[f.id]).map(([id,power])=>({id,name:roomMap[id]?.name||id,power,floor:f.id}));
      const power=circuits.filter(([,c])=>c.demand_floor===f.id).reduce((n,[,c])=>
        n+((historical || modulationPower) ? Number(c.estimated_thermal_power_w)||0 : Number(c.active_configured_flow_l_min)||0),0);
      return {...f,name:f.label,rooms:roomsForFloor,power};
    }).filter(f=>f.power>0&&f.rooms.length>0);
    if(!floorNodes.length)return '<div class="chart-empty">No active room allocations are available for the running circuits.</div>';
    const roomNodes=floorNodes.flatMap(f=>f.rooms).sort((a,b)=>a.floor.localeCompare(b.floor)||a.name.localeCompare(b.name));
    const total=floorNodes.reduce((n,f)=>n+f.power,0);
    const height=Math.max(190,roomNodes.length*56+54);
    const roomStart=45, roomStep=(height-48)/Math.max(1,roomNodes.length);
    roomNodes.forEach((r,i)=>{r.x=245;r.y=roomStart+i*roomStep+roomStep/2;});
    floorNodes.forEach(f=>{
      const ys=f.rooms.map(r=>r.y);
      f.y=ys.reduce((a,b)=>a+b,0)/ys.length;
    });
    const boiler={x:8,y:floorNodes.reduce((n,f)=>n+f.y,0)/floorNodes.length,name:model==="boiler"?"Boiler · gas model":model.includes("modulation")?"Boiler · modulation":"Boiler",power:total};
    const width=value=>Math.max(.8,value/total*34);
    const curve=(a,b)=>{const x1=a.x+12,x2=b.x,mid=(x1+x2)/2;return `M ${x1} ${a.y} C ${mid} ${a.y}, ${mid} ${b.y}, ${x2} ${b.y}`;};
    const links=[
      ...floorNodes.map(f=>({a:boiler,b:f,value:f.power})),
      ...floorNodes.flatMap(f=>f.rooms.map(r=>({a:f,b:r,value:r.power})))
    ];
    const linkSvg=links.map(l=>`<path d="${curve(l.a,l.b)}" fill="none" stroke="var(--hi-green,#2eaa83)" stroke-opacity=".58" stroke-width="${width(l.value).toFixed(2)}"><title>${this._esc(l.a.name||"Boiler")} → ${this._esc(l.b.name)}: ${unit==="kWh"?l.value.toFixed(2):l.value.toFixed(0)} ${unit} estimated</title></path>`).join("");
    const formatValue=value=>unit==="kWh"?value.toFixed(2):value.toFixed(0);
    const node=(n,kind,labelX=n.x+17)=>`<g><rect x="${n.x}" y="${(n.y-8).toFixed(1)}" width="12" height="16" rx="4" class="heat-flow-node ${kind}"/><text x="${labelX}" y="${(n.y-2).toFixed(1)}" class="heat-flow-label">${this._esc(n.name)}</text><text x="${labelX}" y="${(n.y+12).toFixed(1)}" class="heat-flow-value">${formatValue(n.power)} ${unit}</text></g>`;
    const columns='<text x="8" y="18" class="heat-flow-column">HEAT SOURCE</text><text x="122" y="18" text-anchor="middle" class="heat-flow-column">MANIFOLDS</text><text x="245" y="18" class="heat-flow-column">ROOMS</text>';
    const roomSvg=roomNodes.map(r=>node(r,"room")).join("");
    const scale=unit==="W"?1000:1;
    return `<div class="heat-flow-summary"><div><span>${unit==="kWh"?({gas_daily:"Daily gas-reconciled room energy",gas_weekly:"Weekly gas-reconciled room energy",gas_monthly:"Monthly gas-reconciled room energy",gas_season:"Seasonal gas-reconciled room energy",modulation_daily:"Daily modulation energy",modulation_weekly:"Weekly modulation energy",modulation_monthly:"Monthly modulation energy",modulation_season:"Seasonal modulation energy"}[model]||"Room heating energy"):model.includes("modulation")?"Modulation-estimated boiler output":"Estimated active UFH output"}</span><strong>${(total/scale).toFixed(2)} ${unit==="kWh"?"kWh":"kW"}</strong></div><div><span>Downstairs</span><strong>${(allocations.ground_floor?Object.values(allocations.ground_floor).reduce((a,b)=>a+b,0)/scale:0).toFixed(2)} ${unit==="kWh"?"kWh":"kW"}</strong></div><div><span>Upstairs</span><strong>${(allocations.upstairs?Object.values(allocations.upstairs).reduce((a,b)=>a+b,0)/scale:0).toFixed(2)} ${unit==="kWh"?"kWh":"kW"}</strong></div></div><div class="heat-flow-scroll"><svg viewBox="0 0 360 ${height+30}" preserveAspectRatio="xMidYMin meet" role="img" aria-label="Three-layer Sankey diagram showing estimated heat from the boiler to downstairs and upstairs manifolds, then to served rooms">${columns}${linkSvg}${node(boiler,"boiler")}${floorNodes.map(f=>node(f,"manifold")).join("")}${roomSvg}</svg></div><div class="subtle">${model==="boiler"?"Link widths show gas-meter-reconciled room allocations, averaged over burner-on exposure. This is a period average, not live boiler output.":model.includes("modulation")?"Boiler output is estimated from live modulation (25 kW rated output, 3.2 kW minimum while firing) and distributed across active circuits by configured flow, then among served rooms. It is an estimate, not a heat-meter reading.":"Link widths represent estimated thermal power. Room allocations are derived from manually configured circuit flow and an assumed 9°C water temperature drop, divided equally among each circuit served rooms. The boiler total is the sum of the two manifold allocations; it is not a direct measurement of boiler heat output or room heat delivery."}</div>`;;
  }
  _systemFlowDiagram(hydraulics, rooms, pumps) {
    const circuits=Object.entries(hydraulics?.circuits||{});
    if(!circuits.length)return '<div class="chart-empty">Configure UFH circuits to see the live flow diagram.</div>';
    const active=circuits.filter(([,c])=>c.flow_active).length;
    const flow=circuits.reduce((n,[,c])=>n+(Number(c.active_configured_flow_l_min)||0),0);
    const power=Number(hydraulics?.active_estimated_thermal_power_w)||0;
    const floors=[["ground_floor","Downstairs manifold"],["upstairs","Upstairs manifold"]].map(([id,label])=>{const items=circuits.filter(([,c])=>(c.demand_floor||"unassigned")===id);return '<div class="flow-floor"><b>'+label+'</b>'+(items.length?items.map(([key,c])=>{const served=(c.served_rooms||c.demand_rooms||[]).map(x=>rooms[x]?.name||x).join(", ")||"No served rooms";return '<div class="flow-circuit '+(c.flow_active?"flow-active":"")+'"><b>'+this._esc(c.name||key)+'</b><small>'+this._esc(served)+'</small><span>'+Number(c.active_configured_flow_l_min||0).toFixed(2)+' L/min · '+this._fmt(c.estimated_thermal_power_w,"W",0)+'</span></div>';}).join(""):'<small class="subtle">No circuits</small>')+'</div>';}).join("");
    return '<div class="flow-summary"><span>'+active+'/'+circuits.length+' active</span><span>'+flow.toFixed(2)+' L/min</span><strong>'+this._fmt(power/1000,"kW",2)+'</strong></div><div class="flow-source"><b>Boiler / heat source</b><small>'+this._fmt(this._hass.states[this._config.entity]?.attributes?.water_temperature)+' · '+pumps.filter(p=>p.running).length+' pumps running</small></div><div class="flow-connector"></div><div class="flow-floors">'+floors+'</div><div class="subtle">Manual configured flow; thermal output estimated at ΔT=9°C, not measured.</div>';
  }
  _modulationHeatFlowSankey(experiment, hydraulics, rooms) {
    const outputW = Number(experiment?.boiler_modulation_calibrated_output_kw ?? experiment?.boiler_modulation_estimated_output_kw ?? 0) * 1000;
    if (!(outputW > 0)) return '<div class="chart-empty">Waiting for a valid burner-on modulation reading.</div>';

    // Match the hydraulic Sankey's active-circuit selection. Room demand flags
    // can be stale or false while a circuit is still flowing; requiring them
    // here silently removed valid manifold/room paths from the modulation view.
    const active = Object.entries(hydraulics?.circuits || {}).filter(([, c]) =>
      c.flow_active &&
      Number(c.active_configured_flow_l_min || c.configured_flow_l_min || 0) > 0 &&
      Number(c.active_configured_flow_l_min || c.configured_flow_l_min || 0) > 0 &&
      (c.served_rooms || []).some(id => rooms?.[id])
    );
    const totalFlow = active.reduce((sum, [, c]) =>
      sum + Number(c.active_configured_flow_l_min || c.configured_flow_l_min || 0), 0);
    if (!(totalFlow > 0)) return '<div class="chart-empty">Modulation output is available, but no active UFH circuit with a configured flow and served room can receive an allocation.</div>';

    // Allocate the live boiler modulation output by configured active circuit
    // flow. _heatFlowSankey then groups those circuit shares by manifold and
    // splits each circuit among its served rooms, preserving the hydraulic
    // diagram's routing while making all links sum to the modulation total.
    const circuits = Object.fromEntries(active.map(([id, c]) => {
      const flow = Number(c.active_configured_flow_l_min || c.configured_flow_l_min || 0);
      return [id, {...c, estimated_thermal_power_w: outputW * flow / totalFlow}];
    }));
    return this._heatFlowSankey({circuits}, rooms, "modulation");
  }
  _boilerHeatFlowSankey(experiment, rooms) {
    const power = experiment?.boiler_room_interval_average_power_w || {};
    const circuits = {};
    for (const [roomId, watts] of Object.entries(power)) {
      const room = rooms?.[roomId];
      if (!room || !(Number(watts) > 0)) continue;
      circuits["boiler_" + roomId] = {flow_active:true,estimated_thermal_power_w:Number(watts),demand_floor:room.floor,served_rooms:[roomId]};
    }
    if (!Object.keys(circuits).length) return '<div class="chart-empty">Waiting for a heating-gas meter update to establish the experimental allocation.</div>';
    return this._heatFlowSankey({circuits}, rooms, "boiler");
  }

  _dailyHeatFlowSankey(row, method, rooms) {
    if (!row) return '<div class="chart-empty">Daily comparison data is collecting.</div>';
    const key = method === "modulation" ? "modulation_room_energy_kwh" : "hydraulic_room_energy_kwh";
    const energy = row[key] || {};
    const circuits = {};
    for (const [roomId, value] of Object.entries(energy)) {
      const room = rooms?.[roomId];
      if (!room || !(Number(value) > 0)) continue;
      circuits["daily_" + roomId] = {flow_active:false, estimated_thermal_power_w:Number(value), demand_floor:room.floor || "unassigned", served_rooms:[roomId]};
    }
    if (!Object.keys(circuits).length) return '<div class="chart-empty">No room energy has been allocated for this day yet.</div>';
    return this._heatFlowSankey({circuits}, rooms, method + "_daily", "kWh");
  }

  _roomEnergyPeriodSankey(experiment, rooms, method, period) {
    const fields = {
      modulation: {
        daily: "boiler_modulation_daily_room_energy_kwh",
        weekly: "boiler_modulation_weekly_room_energy_kwh",
        monthly: "boiler_modulation_monthly_room_energy_kwh",
        season: "boiler_modulation_heating_season_room_energy_kwh"
      },
      gas_reconciled: {
        daily: "boiler_gas_reconciled_daily_room_energy_kwh",
        weekly: "boiler_gas_reconciled_weekly_room_energy_kwh",
        monthly: "boiler_gas_reconciled_monthly_room_energy_kwh",
        season: "boiler_gas_reconciled_heating_season_room_energy_kwh"
      }
    };
    const field = fields[method]?.[period];
    const energy = field ? (experiment?.[field] || {}) : {};
    const circuits = {};
    for (const [roomId, value] of Object.entries(energy)) {
      const room = rooms?.[roomId];
      if (!room || !(Number(value) > 0)) continue;
      circuits[method + "_" + period + "_" + roomId] = {
        flow_active: false,
        estimated_thermal_power_w: Number(value),
        demand_floor: room.floor || "unassigned",
        served_rooms: [roomId]
      };
    }
    if (!Object.keys(circuits).length) {
      const label = method === "modulation" ? "Modulation" : "Gas-reconciled";
      return '<div class="chart-empty">No ' + label.toLowerCase() + ' room energy is available for this period yet.</div>';
    }
    const model = method === "modulation" ? "modulation_" + period : "gas_" + period;
    return this._heatFlowSankey({circuits}, rooms, model, "kWh");
  }

  _modulationPeriodSankey(experiment, rooms, period) {
    return this._roomEnergyPeriodSankey(experiment, rooms, "modulation", period);
  }

  _gasReconciledPeriodSankey(experiment, rooms, period) {
    return this._roomEnergyPeriodSankey(experiment, rooms, "gas_reconciled", period);
  }

  _dailyAlgorithmEnergyChart(rows, key, title) {
    const data=(rows||[]).filter(d=>d.date&&Number.isFinite(Number(d[key])));
    if(!data.length)return '<div class="chart-empty">Daily comparison data is collecting.</div>';
    const max=Math.max(.1,...data.map(d=>Number(d[key])||0)),width=360/data.length;
    const bars=data.map((d,i)=>{const x=36+i*width+width*.15,value=Number(d[key])||0,h=value/max*78,label=String(d.date).slice(5);return '<rect x="'+x.toFixed(1)+'" y="'+(98-h).toFixed(1)+'" width="'+Math.max(2,width*.65).toFixed(1)+'" height="'+h.toFixed(1)+'" rx="2" class="bar-gas"><title>'+this._esc(d.date)+': '+value.toFixed(3)+' kWh</title></rect>'+(i%Math.max(1,Math.ceil(data.length/7))===0?'<text x="'+(x+width*.32).toFixed(1)+'" y="116" text-anchor="middle" class="chart-label">'+this._esc(label)+'</text>':'');}).join('');
    return '<div class="chart-wrap"><div class="chart-heading"><strong>'+this._esc(title)+'</strong><span>kWh / day</span></div><svg viewBox="0 0 400 128" role="img" aria-label="'+this._esc(title)+'"><line x1="34" y1="20" x2="394" y2="20" class="chart-grid"/><line x1="34" y1="59" x2="394" y2="59" class="chart-grid"/><line x1="34" y1="98" x2="394" y2="98" class="chart-grid"/>'+bars+'</svg></div>';
  }

  _demandTimeline(rooms, hours=24) {
    const end=Date.now(), start=end-hours*3600000, width=720;
    const rows=rooms.map(room=>{
      const bars=(room.demand_history||[]).map(item=>{
        const a=Date.parse(item.start), b=Date.parse(item.end);
        if(!Number.isFinite(a)||!Number.isFinite(b)||b<=start||a>=end)return "";
        const x=Math.max(0,(Math.max(a,start)-start)/(end-start)*width), right=Math.min(width,(Math.min(b,end)-start)/(end-start)*width);
        const duration=this._duration((b-a)/1000);
        return `<rect x="${x.toFixed(1)}" y="3" width="${Math.max(1,right-x).toFixed(1)}" height="20" rx="5" class="${item.active?"demand-active":"demand-complete"}"><title>${this._esc(new Date(a).toLocaleString())} – ${this._esc(new Date(b).toLocaleString())} · ${duration}</title></rect>`;
      }).join("");
      return `<div class="demand-row"><div class="demand-room"><strong>${this._esc(room.name)}</strong><span class="demand-status ${room.demand?"active":""}">${room.demand?"Requesting":"Idle"}</span></div><svg viewBox="0 0 ${width} 26" preserveAspectRatio="none" role="img" aria-label="Demand timeline for ${this._esc(room.name)}"><line x1="0" y1="13" x2="${width}" y2="13" class="demand-track"/>${bars}</svg></div>`;
    }).join("");
    const ticks=hours===2?["−2h","−1h 30m","−1h","−30m","Now"]:hours===4?["−4h","−3h","−2h","−1h","Now"]:hours===12?["−12h","−9h","−6h","−3h","Now"]:["−24h","−18h","−12h","−6h","Now"];
    return `<div class="demand-axis">${ticks.map(t=>`<span>${t}</span>`).join("")}</div>${rows||'<div class="chart-empty">No rooms configured.</div>'}`;
  }
  _energyChart(days, rangeHours=720) {
    const cutoff = new Date(Date.now() - rangeHours * 3600000).toLocaleDateString("en-CA");
    const rows = (days || []).filter(d => d.date >= cutoff && (Number.isFinite(Number(d.gas_kwh)) || Number.isFinite(Number(d.electricity_kwh))));
    if (rows.length < 1) return '<div class="chart-empty">Daily meter history is building up for this range.</div>';
    const max = Math.max(1, ...rows.flatMap(d => [Number(d.gas_kwh) || 0, Number(d.electricity_kwh) || 0]));
    const width = 360 / rows.length;
    const bars = rows.map((d, i) => {
      const gx = 36 + i * width + width * .12, ex = gx + width * .34;
      const gh = (Number(d.gas_kwh) || 0) / max * 78, eh = (Number(d.electricity_kwh) || 0) / max * 78;
      const label = String(d.date || "").slice(5);
      return `<rect x="${gx.toFixed(1)}" y="${(98-gh).toFixed(1)}" width="${Math.max(2,width*.27).toFixed(1)}" height="${gh.toFixed(1)}" rx="2" class="bar-gas"><title>${this._esc(label)} gas: ${(Number(d.gas_kwh)||0).toFixed(2)} kWh</title></rect><rect x="${ex.toFixed(1)}" y="${(98-eh).toFixed(1)}" width="${Math.max(2,width*.27).toFixed(1)}" height="${eh.toFixed(1)}" rx="2" class="bar-electric"><title>${this._esc(label)} electricity: ${(Number(d.electricity_kwh)||0).toFixed(2)} kWh</title></rect>${i % Math.max(1,Math.ceil(rows.length/7)) === 0 ? `<text x="${(gx+width*.25).toFixed(1)}" y="116" text-anchor="middle" class="chart-label">${this._esc(label)}</text>` : ""}`;
    }).join("");
    return `<div class="chart-wrap"><div class="chart-heading"><strong>Daily energy · last ${rows.length} days</strong><span>kWh</span></div><svg viewBox="0 0 400 128" role="img" aria-label="Daily gas and electricity consumption"><line x1="34" y1="20" x2="394" y2="20" class="chart-grid"/><line x1="34" y1="59" x2="394" y2="59" class="chart-grid"/><line x1="34" y1="98" x2="394" y2="98" class="chart-grid"/>${bars}</svg><div class="chart-legend"><span><i class="legend-gas"></i>Gas</span><span><i class="legend-electric"></i>Electricity</span></div></div>`;
  }
  _pwmCountdownText(floorId, now = Date.now()) {
    const nextAt = this._pwmNextAt?.[floorId];
    if (!Number.isFinite(nextAt)) return "—";
    const remaining = Math.max(0, Math.ceil((nextAt - now) / 1000));
    return `${String(Math.floor(remaining / 60)).padStart(2, "0")}:${String(remaining % 60).padStart(2, "0")}`;
  }
  _updatePwmCountdownDisplay() {
    for (const floorId of ["ground_floor", "upstairs"]) {
      const node = this.shadowRoot?.querySelector(`[data-pwm-timer="${floorId}"]`);
      if (node) node.textContent = this._pwmCountdownText(floorId);
    }
  }
  _startPwmCountdownTicker() {
    if (this._pwmTicker) return;
    this._updatePwmCountdownDisplay();
    this._pwmTicker = setInterval(() => this._updatePwmCountdownDisplay(), 1000);
  }
  _overviewAttributes(state) {
    // Prefer the authenticated, on-demand WebSocket snapshot. It carries the
    // complete live room and analysis data without creating Recorder entities.
    if (this._dashboardData && typeof this._dashboardData === "object") return this._dashboardData;
    const fallback = state?.attributes || {};
    const expected = Number(fallback.overview_payload_part_count || 0);
    // Overview payload entities are attached to the dedicated Audits device,
    // so Home Assistant prefixes their entity IDs with "_audits_overview".
    // Keep the original prefix as a compatibility fallback for older installs.
    const prefixes = [
      this._config.entity + "_payload_part_",
      this._config.entity.replace(/_overview$/, "_audits_overview") + "_payload_part_"
    ];
    for (const prefix of prefixes) {
      const parts = Object.entries(this._hass?.states || {})
        .filter(([entityId]) => entityId.startsWith(prefix))
        .map(([entityId, partState]) => ({
          index: Number(entityId.slice(prefix.length)),
          chunk: partState?.attributes?.payload_json_chunk
        }))
        // The integration pre-creates a fixed pool of chunk entities. Empty
        // slots beyond overview_payload_part_count are expected and must not
        // be counted as missing payload parts.
        .filter(part =>
          Number.isInteger(part.index) &&
          part.index > 0 &&
          (expected <= 0 || part.index <= expected) &&
          typeof part.chunk === "string" &&
          part.chunk.length > 0
        )
        .sort((a, b) => a.index - b.index);
      if (!parts.length || (expected > 0 && parts.length !== expected)) continue;
      if (parts.some((part, index) => part.index !== index + 1)) continue;
      try {
        return JSON.parse(parts.map(part => part.chunk).join(""));
      } catch (error) {
        console.warn("Heating Intelligence overview payload is incomplete; trying the next entity prefix", error);
      }
    }
    console.warn("Heating Intelligence overview payload chunks were not found or were incomplete; using legacy attributes");
    return fallback;
  }
  _render() {
    if (!this.shadowRoot || !this._hass || !this._config) return;
    const state = this._hass.states[this._config.entity];
    const attrs = this._overviewAttributes(state);
    const pendingLearningCount = Number(attrs.learning_questions?.pending_count || 0);
    const rooms = attrs.rooms || {};
    const pumpEntries = Object.entries(attrs.pumps || {});
    const pumps = pumpEntries.map(([id, pump]) => ({id, ...pump})).sort((a,b) => a.name.localeCompare(b.name));
    // Countdown deadlines come from the backend coordinator. The card only
    // formats them; it never creates, persists, or restarts a pump timer.
    this._pwmNextAt = this._pwmNextAt || {};
    for (const floorId of ["ground_floor", "upstairs"]) {
      const deadline = attrs.pwm_timers?.[floorId]?.next_at;
      this._pwmNextAt[floorId] = deadline ? Date.parse(deadline) : null;
    }
    this._startPwmCountdownTicker();
    const entries = Object.values(rooms).sort((a,b) => a.name.localeCompare(b.name));
    const downstairsRooms = entries.filter((room) => room.floor === "ground_floor");
    const upstairsRooms = entries.filter((room) => room.floor === "upstairs");
    const unassignedRooms = entries.filter((room) => !["ground_floor", "upstairs"].includes(room.floor));
    // Match the live modulation Sankey: calibrated boiler output is allocated
    // across active configured UFH flow, then each circuit share is split
    // equally among its served rooms. Do not fall back to the legacy 9°C model.
    const experiment = attrs.boiler_energy_experiment || {};
    const circuits = attrs.ufh_hydraulics?.circuits || {};
    const modulationOutputW = Number(
      experiment.boiler_modulation_calibrated_output_kw ??
      experiment.boiler_modulation_estimated_output_kw
    ) * 1000;
    const eligibleCircuits = Object.entries(circuits).filter(([, circuit]) =>
      circuit.flow_active &&
      Number(circuit.active_configured_flow_l_min || 0) > 0 &&
      (circuit.served_rooms || []).some(id => rooms[id])
    );
    const totalEligibleFlow = eligibleCircuits.reduce((sum, [, circuit]) =>
      sum + Number(circuit.active_configured_flow_l_min || circuit.configured_flow_l_min || 0), 0);
    const roomModulationPowerW = {};
    if (Number.isFinite(modulationOutputW) && modulationOutputW > 0 && totalEligibleFlow > 0) {
      for (const [, circuit] of eligibleCircuits) {
        const flow = Number(circuit.active_configured_flow_l_min || circuit.configured_flow_l_min || 0);
        const served = (circuit.served_rooms || []).filter(id => rooms[id]);
        if (!served.length) continue;
        const circuitPower = modulationOutputW * flow / totalEligibleFlow;
        for (const roomId of served) {
          roomModulationPowerW[roomId] = (roomModulationPowerW[roomId] || 0) + circuitPower / served.length;
        }
      }
    }
    const hasModulationAllocation = Object.keys(roomModulationPowerW).length > 0;
    const roomRenderer = (list) => list.length ? list.map((room) => `<div class="simple-room">
      <div class="simple-room-main"><strong>${this._esc(room.name)}</strong>${this._entityValue(room.name + " Temperature", this._fmt(room.temperature))}</div>
      <div class="simple-room-meta">
        <span class="simple-state ${room.demand ? "is-heating" : ""}">${room.demand ? "Heating requested" : "No heat demand"}</span>
        ${room.window_entity && room.window_state_known && room.window_open ? '<span class="simple-alert">Window open</span>' : ""}
        ${room.window_entity && !room.window_state_known ? '<span class="simple-muted">Window unavailable</span>' : ""}
        <span class="simple-muted">Heat ${this._entityValue(room.name + " Estimated Modulation Heating Power", hasModulationAllocation ? this._fmt(roomModulationPowerW[room.id] || 0, "W", 0) : "—")}</span>
      </div>
      ${this._roomBoundaryPanel(room)}
    </div>`).join("") : '<p class="simple-muted">No rooms configured.</p>';
    const thermalRanking = entries.filter((r) => r.heat_retention_hours_per_degree != null)
      .sort((a,b) => b.heat_retention_hours_per_degree - a.heat_retention_hours_per_degree);
    const selected = entries.find((r) => r.id === this._selectedRoom) || entries[0];
    if (selected) this._selectedRoom = selected.id;
    const pumpCards = pumps.map((p) => `
      <div class="pump">
        <div class="pump-head"><strong>${this._esc(p.name)}</strong><span class="${p.running ? "active" : ""}">${p.running ? "Running" : "Stopped"}</span></div>
        <div class="pump-values">
          <div><span>Power</span>${this._entityValue(p.name + " Pump Power", this._fmt(p.power, "W"))}</div>
          <div><span>Energy total</span>${this._entityValue(p.name + " Pump Energy", this._fmt(p.energy, "kWh", 2))}</div>
          <div><span>Cycles</span>${this._entityValue(p.name + " Pump Cycle Count", String(p.cycle_count ?? 0))}</div>
          <div><span>Total runtime</span>${this._entityValue(p.name + " Pump Runtime", this._fmt((p.total_runtime_seconds ?? 0) / 3600, "h", 2))}</div>
          <div><span>Current cycle</span><strong>${p.running ? this._duration(p.current_cycle_seconds) : "—"}</strong></div>
          <div><span>Last cycle</span><strong>${this._duration(p.last_cycle_duration_seconds)}</strong></div>
          <div><span>Energy today</span>${this._entityValue(p.name + " Pump Energy Today", this._fmt(p.daily_energy_kwh, "kWh", 3))}</div>
          <div><span>Runtime today</span>${this._entityValue(p.name + " Pump Runtime Today", this._fmt((p.daily_runtime_seconds ?? 0) / 3600, "h", 2))}</div>
          <div><span>Cycles today</span>${this._entityValue(p.name + " Pump Cycles Today", String(p.daily_cycle_count ?? 0))}</div>
        </div>
      </div>`).join("");


    const sync = attrs.pump_synchronization || {};
    const syncLabel = ({ synchronised:"Synchronised", out_of_sync:"Out of sync", single_pump_cycle:"Single-pump cycle (OK)", unknown:"No comparison yet" })[sync.status] || sync.status || "—";
    const syncClass = sync.status === "out_of_sync" ? "warning" : sync.status === "synchronised" || sync.status === "single_pump_cycle" ? "active" : "";
    const insights = attrs.insights || [];
    const insightCards = insights.length ? insights.map((item) => '<article class="insight ' + (item.severity === "warning" ? "insight-warning" : "insight-info") + '"><div class="insight-top"><span class="insight-dot"></span><strong>' + this._esc(item.title) + '</strong><span class="severity">' + (item.severity === "warning" ? "Review" : "Insight") + '</span></div><p>' + this._esc(item.detail) + '</p><small>' + this._esc(item.recommendation) + '</small></article>').join("") : '<div class="empty-insights">No operational issues detected from the available observations.</div>';
    const roomOptions = entries.map((r) => `<option value="${this._esc(r.id)}" ${selected?.id === r.id ? "selected" : ""}>${this._esc(r.name)}</option>`).join("");
    const roomDetail = selected ? `
      ${this._roomBoundaryPanel(selected)}
      <div class="detail-grid">
        <div class="metric"><span>Floor</span><strong>${this._esc(selected.floor_label || "Unassigned")}</strong></div>
        <div class="metric"><span>Room temperature</span>${this._entityValue(selected.name + " Temperature", this._fmt(selected.temperature))}</div>
        <div class="metric"><span>Measured air changes per hour</span><strong>${this._fmt(selected.air_changes_per_hour, "ACH", 2)}</strong><div class="subtle">User-entered room measurement; not a live reading.</div></div>
        <div class="metric"><span>Relative humidity</span>${selected.humidity_entity ? this._entityValue(selected.name + " Humidity", selected.humidity == null ? "Unavailable" : this._fmt(selected.humidity, "%", 0) + " · " + (selected.humidity_status || "—")) : "<strong>Not configured</strong>"}<div class="subtle">${selected.humidity_status === "low" ? "Air is dry; consider comfort and static/dryness." : selected.humidity_status === "high" ? "Humidity is elevated; monitor condensation and ventilation." : selected.humidity_status === "comfortable" ? "Within the configured indicative comfort band (30–60%)." : ""}</div></div>
        <div class="metric"><span>CO₂ concentration</span>${selected.co2_entity ? this._entityValue(selected.name + " CO2", selected.co2_ppm == null ? "Unavailable" : this._fmt(selected.co2_ppm, "ppm", 0) + " · " + (selected.co2_status || "—")) : "<strong>Not configured</strong>"}<div class="subtle">${selected.co2_status === "good" ? "Good ventilation indicator." : selected.co2_status === "elevated" ? "Ventilation may be beneficial." : selected.co2_status === "high" ? "Ventilate the room." : selected.co2_status === "very_high" ? "High CO₂ reading; ventilate and check the sensor." : ""}</div></div>
        <div class="metric"><span>Indoor air assessment</span><strong class="${selected.air_quality_assessment?.status === "attention" ? "warning" : selected.air_quality_assessment?.status === "good" ? "active" : ""}">${this._esc(selected.air_quality_assessment?.status || "No readings")}</strong><div class="subtle">${this._esc(selected.air_quality_assessment?.recommendation || "Configure room CO2 and/or humidity sensors for live interpretation.")}</div></div>
        <div class="metric"><span>Heating demand</span><strong class="${selected.demand ? "active" : ""}">${selected.demand ? "Requested" : "Not requested"}</strong></div>
        <div class="metric"><span>Estimated modulation heating power</span>${this._entityValue(selected.name + " Estimated Modulation Heating Power", this._fmt(selected.modulation_heating_power_w, "W", 0))}<div class="subtle">Allocated from calibrated boiler modulation and active configured circuit flow.</div></div>
        <div class="metric"><span>Window</span><strong class="${selected.window_open ? "warning" : ""}">${selected.window_entity ? (selected.window_state_known ? (selected.window_open ? "Open" : "Closed") : "Unavailable") : "Not configured"}</strong></div>
        <div class="metric"><span>Demand today</span>${this._entityValue(selected.name + " Heating Demand Today", this._fmt((selected.demand_seconds_today ?? 0) / 3600, "h", 2))}</div>
        <div class="metric"><span>Demand this week</span>${this._entityValue(selected.name + " Heating Demand This Week", this._fmt((selected.demand_seconds_week ?? 0) / 3600, "h", 2))}</div>
        <div class="metric"><span>Demand this month</span>${this._entityValue(selected.name + " Heating Demand This Month", this._fmt((selected.demand_seconds_month ?? 0) / 3600, "h", 2))}</div>
        <div class="metric"><span>Cycles today / week / month</span><strong>${this._entityValue(selected.name + " Heating Cycles Today", String(selected.cycles_today ?? 0))} / ${this._entityValue(selected.name + " Heating Cycles This Week", String(selected.cycles_week ?? 0))} / ${this._entityValue(selected.name + " Heating Cycles This Month", String(selected.cycles_month ?? 0))}</strong></div>
        <div class="metric"><span>Average cycle this week</span>${this._entityValue(selected.name + " Average Heating Cycle This Week", selected.average_cycle_seconds_week == null ? "—" : this._duration(selected.average_cycle_seconds_week))}</div>
        <div class="metric"><span>Shortest / longest cycle</span><strong>${this._entityValue(selected.name + " Shortest Heating Cycle This Week", selected.shortest_cycle_seconds_week == null ? "—" : this._duration(selected.shortest_cycle_seconds_week))} / ${this._entityValue(selected.name + " Longest Heating Cycle This Week", selected.longest_cycle_seconds_week == null ? "—" : this._duration(selected.longest_cycle_seconds_week))}</strong></div>
        <div class="metric"><span>Current cycle</span>${this._entityValue(selected.name + " Current Heating Cycle Duration", selected.demand ? this._duration(selected.active_cycle_seconds) : "—")}</div>
        <div class="metric"><span>Total cycles observed</span>${this._entityValue(selected.name + " Heating Cycles Total", String(selected.total_cycles ?? 0))}</div>
        <div class="metric"><span>Temperature change · 1h / 6h / 24h</span><strong>${this._entityValue(selected.name + " Temperature Change 1h", this._fmt(selected.temperature_change_1h))} / ${this._entityValue(selected.name + " Temperature Change 6h", this._fmt(selected.temperature_change_6h))} / ${this._entityValue(selected.name + " Temperature Change 24h", this._fmt(selected.temperature_change_24h))}</strong></div>
        <div class="metric"><span>Heating response · +0.5°C ${this._info("Heating response · +0.5°C", this._metricHelp("Heating response · +0.5°C"))}</span>${this._entityValue(selected.name + " Heating Response", selected.heating_response_minutes == null ? "—" : this._fmt(selected.heating_response_minutes, "min"))}</div>
        <div class="metric"><span>Cooling rate · windows closed ${this._info("Cooling rate · windows closed", this._metricHelp("Cooling rate · windows closed"))}</span>${this._entityValue(selected.name + " Cooling Rate", this._fmt(selected.cooling_rate_c_per_hour, "°C/h", 2))}</div>
        <div class="metric"><span>Heat retention · per 1°C ${this._info("Heat retention · per 1°C", this._metricHelp("Heat retention · per 1°C"))}</span>${this._entityValue(selected.name + " Heat Retention", this._fmt(selected.heat_retention_hours_per_degree, "h/°C", 1))}</div>
        <div class="metric"><span>Room floor area</span><strong>${this._fmt(selected.area_m2, "m²", 1)}</strong></div>
        <div class="metric"><span>Room efficiency score ${this._info("Room efficiency score", this._metricHelp("Room efficiency score"))}</span><strong class="${selected.score == null ? "" : selected.score >= 70 ? "active" : selected.score < 45 ? "warning" : ""}">${selected.score == null ? "Collecting data" : selected.score + " / 100"}</strong></div>
        <div class="metric"><span>Observed heat-loss indicator ${this._info("Observed heat-loss indicator", this._metricHelp("Observed heat-loss indicator"))}</span><strong>${this._fmt(selected.observed_heat_loss_c_per_hour, "°C/h", 2)}</strong></div>
        <div class="metric"><span>Temperature samples</span><strong>${selected.temperature_samples ?? selected.temperature_sample_count ?? 0}</strong></div>
        <div class="metric"><span>Window open during demand today</span>${this._entityValue(selected.name + " Window Open During Demand Today", this._fmt((selected.window_open_demand_seconds_today ?? 0) / 3600, "h", 2))}</div>
      </div>${this._temperatureChart(selected, attrs.predictions?.rooms?.[selected.id], attrs.predictions?.comfort_target_c ?? 21)}<div class="subtle">Demand source: ${this._esc(selected.demand_state ?? "Unavailable")}. Any available state counts as demand; unavailable means no demand.</div>` :
      `<p class="subtle">No rooms configured yet.</p>`;
    const openSections = new Set(
      [...this.shadowRoot.querySelectorAll("details[open] > summary")]
        .map((summary) => summary.textContent)
    );
    this.shadowRoot.innerHTML = `
      <style>
        :host{display:block;color:var(--primary-text-color);--hi-blue:#3989d6;--hi-green:#249c70;--hi-amber:#d89127;--hi-red:#d45c52}
        ha-card{padding:14px;overflow:hidden}
        .entity-value{cursor:pointer;text-decoration:underline;text-decoration-style:dotted;text-underline-offset:3px}
        .entity-value:hover{color:var(--primary-color)}
        .entity-value:focus-visible{outline:2px solid var(--primary-color);outline-offset:3px;border-radius:3px}
        .hero{position:relative;margin:-18px -18px 9px;padding:14px 16px 12px;background:linear-gradient(120deg,rgba(41,112,184,.22),rgba(36,156,112,.12));border-bottom:1px solid var(--divider-color)}
        .hero h2{font-size:1.28rem;font-weight:750;letter-spacing:-.02em;margin:0 0 5px}
        .hero p{margin:0;color:var(--secondary-text-color);font-size:.82rem}
        .hero-line{display:flex;align-items:center;justify-content:space-between;gap:12px}
        .live-pill{white-space:nowrap;border-radius:999px;padding:5px 10px;background:rgba(36,156,112,.15);color:var(--hi-green);font-size:.72rem;font-weight:700}.export-button{display:inline-flex;align-items:center;justify-content:center;white-space:nowrap;border:1px solid var(--primary-color);border-radius:8px;padding:6px 9px;background:var(--secondary-background-color);color:var(--primary-text-color);font:inherit;font-size:.72rem;font-weight:700;text-decoration:none}.export-button:hover{border-color:var(--primary-color);background:var(--secondary-background-color)}.hero-actions{display:flex;align-items:center;gap:7px;flex-wrap:wrap;justify-content:flex-end}
        .simple-home{display:grid;gap:10px;margin:8px 0 4px}
        .simple-summary{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
        .simple-stat{padding:9px 10px;border:1px solid var(--divider-color);border-radius:10px;background:var(--secondary-background-color)}
        .simple-stat span{display:block;color:var(--secondary-text-color);font-size:.7rem;margin-bottom:4px}
        .simple-stat strong{font-size:1.12rem;font-weight:750}
        .simple-floor-sections{display:grid;grid-template-columns:minmax(0,1fr);gap:8px}.simple-room-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:12px}.simple-room-grid .simple-room{min-width:0}.simple-room-grid .simple-room-main{align-items:flex-start}.simple-room-grid .simple-room-main strong{font-size:.76rem}.simple-room-grid .simple-room-boundary{margin-top:6px;font-size:.78rem}.simple-heat-loss{color:#315f9b;font-weight:700}.simple-heat-gain{color:#e05252;font-weight:700}.simple-boundary-unavailable{color:var(--secondary-text-color);font-weight:600}.simple-room-meta{display:flex;flex-wrap:wrap;gap:4px;font-size:.68rem}.simple-room-grid .simple-temp{font-size:.76rem}.simple-pump-columns{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;align-items:start}.pump-floor{min-width:0;padding:8px 8px}.pump-floor .simple-heading{font-size:.72rem}.pump-floor .simple-pump{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px;align-items:start}.pump-floor .simple-pump strong{font-size:.72rem}.pump-floor .simple-state{font-size:.68rem}.pump-floor .simple-temp{grid-column:2;font-size:.72rem}
        .simple-floor-sections .simple-section{min-width:0;padding:8px 10px}
        .simple-section{border:1px solid var(--divider-color);border-radius:10px;padding:8px 10px}
        .simple-heading{font-size:.8rem;font-weight:750;margin-bottom:5px}
        .simple-heading-timer{display:flex;align-items:center;justify-content:space-between;gap:8px}
        .pwm-countdown{font-size:.82rem;font-weight:750;font-variant-numeric:tabular-nums;letter-spacing:.04em;color:var(--primary-color);white-space:nowrap}
        .simple-room{padding:7px 0;border-top:1px solid var(--divider-color)}
        .simple-room-main,.simple-pump{display:flex;align-items:center;justify-content:space-between;gap:8px}
        .simple-room-main strong,.simple-pump strong{font-size:.83rem;min-width:0;overflow-wrap:anywhere}
        .simple-temp{font-size:.85rem;font-weight:700;white-space:nowrap}
        .simple-room-meta{display:flex;flex-wrap:wrap;gap:8px;margin-top:3px;font-size:.7rem;color:var(--secondary-text-color)}
        .simple-state{color:var(--secondary-text-color)}
        .simple-state.is-heating{color:var(--hi-green);font-weight:700}
        .simple-alert{color:var(--hi-amber);font-weight:700}
        .simple-muted{color:var(--secondary-text-color);font-size:.72rem}
        .simple-pump{padding:7px 0;border-top:1px solid var(--divider-color)}
        .simple-alert-row{display:grid;gap:2px;padding:6px 0;border-top:1px solid var(--divider-color);font-size:.75rem}
        .simple-alert-row strong{color:var(--hi-amber)}
        ha-card.home-view .overview,ha-card.home-view details.section{display:none}
        .overview,.detail-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px}
        .boundary-panel{margin:0 0 8px;padding:8px;border:1px solid var(--divider-color);border-radius:10px;background:var(--card-background-color)}.boundary-heading{display:flex;justify-content:space-between;gap:8px;align-items:center;margin-bottom:6px;font-size:.8rem}.boundary-panel .overview{margin-bottom:5px}
        .metric,.pump{min-width:0;background:var(--secondary-background-color);border:1px solid var(--divider-color);border-radius:8px;padding:6px 7px}
        .metric{position:relative;overflow:hidden}
        .metric:before{content:"";position:absolute;left:0;top:10px;bottom:10px;width:3px;border-radius:0 4px 4px 0;background:var(--hi-blue);opacity:.8}
        .metric span,.pump-values span{display:block;color:var(--secondary-text-color);font-size:.72rem;margin-bottom:4px}
        .metric strong,.pump strong{font-size:1.03rem;font-weight:700;overflow-wrap:anywhere;line-height:1.3}
        .active{color:var(--hi-green)} .warning{color:var(--hi-amber)} .danger{color:var(--hi-red)}
        .info-button{display:inline-grid;place-items:center;flex:0 0 17px;width:17px;height:17px;padding:0;border:1px solid var(--secondary-text-color);border-radius:50%;background:transparent;color:var(--secondary-text-color);font:700 11px/1 sans-serif;cursor:pointer;vertical-align:middle}.info-button:focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}.info-popover{display:none;margin-top:5px;padding:8px 10px;border-left:3px solid var(--hi-blue);border-radius:5px;background:var(--card-background-color);color:var(--secondary-text-color);font-size:.75rem;line-height:1.45}.info-popover.open{display:block}.heatmap-room{display:grid;grid-template-columns:78px minmax(0,1fr) 65px;align-items:center;gap:6px;padding:5px 0;border-bottom:1px solid var(--divider-color)}.heatmap-room strong{font-size:.72rem;overflow-wrap:anywhere}.heatmap-room small{font-size:.65rem;color:var(--secondary-text-color);text-align:right}.heatmap-grid{display:grid;grid-template-columns:repeat(24,minmax(2px,1fr));gap:2px}.heat-cell{height:12px;border-radius:2px;background:color-mix(in srgb,var(--hi-green) calc(var(--heat)*100%),var(--divider-color));opacity:calc(.35 + var(--heat)*.65)}.heatmap-labels{display:flex;justify-content:space-between;color:var(--secondary-text-color);font-size:.65rem;margin:6px 0}.comparison-heading{font-size:.75rem;color:var(--secondary-text-color);margin:4px 0 7px}.section{margin-top:4px;border:1px solid var(--divider-color);border-radius:12px;overflow:hidden}.section-title{display:flex;align-items:center;gap:6px;font-size:.82rem;font-weight:750;margin:0;padding:7px 9px;cursor:pointer;list-style:none}.section-title::-webkit-details-marker{display:none}.section-title:after{content:"＋";margin-left:auto;color:var(--secondary-text-color);font-weight:500}details[open]>.section-title:after{content:"−"}.section-content{padding:0 7px 7px}
        .section-title:before{content:"";width:4px;height:16px;border-radius:4px;background:var(--hi-blue)}
        .pumps{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}.pumps>.metric strong{display:block;font-size:1.02rem;line-height:1.25}.ufh-configured{display:block;margin-top:3px;color:var(--secondary-text-color);font-size:.68rem;font-weight:500}.pump{background:linear-gradient(135deg,var(--secondary-background-color),var(--card-background-color))}
        .pump-head{display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:6px}
        .pump-head strong{font-size:1rem}.pump-head span{font-size:.72rem;font-weight:750;padding:5px 9px;border-radius:999px;background:var(--secondary-background-color);color:var(--secondary-text-color)}
        .pump-head span.active{background:rgba(36,156,112,.14);color:var(--hi-green)}
        .pump-values{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px}
        select{width:100%;box-sizing:border-box;padding:7px 9px;border-radius:11px;border:1px solid var(--divider-color);color:var(--primary-text-color);background:var(--card-background-color);font:inherit;margin-bottom:10px}

        .chart-wrap{margin:5px 0 2px;padding:6px;border:1px solid var(--divider-color);border-radius:12px;background:var(--secondary-background-color)}
        .chart-heading{display:flex;justify-content:space-between;gap:8px;font-size:.78rem;margin-bottom:4px}.chart-heading span{color:var(--secondary-text-color)}
        .chart-wrap svg{display:block;width:100%;height:auto;overflow:visible}
        .chart-grid{stroke:var(--divider-color);stroke-width:1;stroke-dasharray:3 4}
        .chart-target{stroke:var(--hi-amber);stroke-width:1.5;stroke-dasharray:5 4}
        .chart-actual{fill:none;stroke:var(--hi-blue);stroke-width:2.6;stroke-linecap:round;stroke-linejoin:round}
        .chart-forecast{fill:none;stroke:var(--hi-green);stroke-width:2.6;stroke-dasharray:5 4;stroke-linecap:round;stroke-linejoin:round}
        .chart-label{font-size:9px;fill:var(--secondary-text-color)}
        .chart-legend{display:flex;flex-wrap:wrap;gap:7px;font-size:.68rem;color:var(--secondary-text-color);margin-top:3px}
        .chart-legend span{display:flex;align-items:center;gap:5px}.chart-legend i{display:inline-block;width:13px;height:3px;border-radius:2px}
        .legend-actual{background:var(--hi-blue)}.legend-forecast{background:var(--hi-green)}.legend-target{background:var(--hi-amber)}.legend-gas{background:#d89127}.legend-electric{background:#3989d6}
        .bar-gas{fill:#d89127}.bar-electric{fill:#3989d6}.demand-band{fill:var(--hi-green);opacity:.09}.legend-demand{height:8px!important;background:var(--hi-green);opacity:.25}
        .tabs{display:grid;grid-template-columns:repeat(5,1fr);gap:5px;margin:5px 0 10px}.tab{border:1px solid var(--divider-color);border-radius:9px;padding:9px 5px;background:var(--secondary-background-color);color:var(--secondary-text-color);font:inherit;font-size:.8rem;font-weight:700}.tab[aria-selected="true"]{background:rgba(57,137,214,.16);border-color:var(--hi-blue);color:var(--primary-text-color)}.demand-row{display:grid;grid-template-columns:100px minmax(0,1fr);align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--divider-color)}.demand-room{display:grid;gap:3px;min-width:0}.demand-room strong{font-size:.76rem;overflow-wrap:anywhere}.demand-status{font-size:.63rem;color:var(--secondary-text-color)}.demand-status.active{color:var(--hi-green);font-weight:700}.demand-row svg{width:100%;height:26px;background:var(--card-background-color);border-radius:6px}.demand-track{stroke:var(--divider-color);stroke-width:3}.demand-complete{fill:var(--hi-blue)}.demand-active{fill:var(--hi-green)}.demand-axis{display:flex;justify-content:space-between;color:var(--secondary-text-color);font-size:.64rem;margin:4px 0 7px}.demand-controls{display:flex;gap:5px;margin:7px 0}.demand-controls button{border:1px solid var(--divider-color);border-radius:8px;padding:6px 10px;background:var(--secondary-background-color);color:var(--primary-text-color)}.demand-controls button[aria-pressed="true"]{border-color:var(--hi-blue);background:rgba(57,137,214,.16)}.chart-empty{padding:8px 7px;color:var(--secondary-text-color);font-size:.76rem;border:1px dashed var(--divider-color);border-radius:10px;margin:10px 0}
        .system-line{fill:none;stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}.line-0{stroke:#3989d6}.line-1{stroke:#249c70}.line-2{stroke:#d89127}.line-3{stroke:#a678d2}.system-legend{background:#3989d6}.legend-1{background:#249c70}.legend-2{background:#d89127}.legend-3{background:#a678d2}.chart-axis{display:flex;justify-content:space-between;font-size:.62rem;color:var(--secondary-text-color)}.system-ranges{display:flex;gap:5px;margin:7px 0}.system-ranges button{border:1px solid var(--divider-color);border-radius:8px;padding:6px 10px;background:var(--secondary-background-color);color:var(--primary-text-color)}.system-ranges button[aria-pressed="true"]{border-color:var(--hi-blue);background:rgba(57,137,214,.16)}.flow-summary{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin:8px 0}.flow-summary>*{padding:8px;border:1px solid var(--divider-color);border-radius:9px;font-size:.75rem}.flow-summary strong{font-size:1rem}.flow-source{text-align:center;padding:10px;border:1px solid var(--hi-blue);border-radius:10px;background:rgba(57,137,214,.08)}.flow-source small,.flow-circuit small,.allocation-row small{display:block;color:var(--secondary-text-color);font-size:.68rem;margin-top:3px}.flow-connector{height:15px;width:2px;background:var(--hi-blue);margin:auto}.flow-floors{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.flow-floor{padding:8px;border:1px solid var(--divider-color);border-radius:10px;min-width:0}.flow-circuit{margin-top:6px;padding:7px;border:1px solid var(--divider-color);border-radius:8px;font-size:.72rem}.flow-circuit>span{display:block;margin-top:4px;font-weight:700}.flow-circuit.flow-active{border-color:var(--hi-green);background:rgba(36,156,112,.08)}.allocation-row{display:grid;gap:5px;padding:7px 0;border-bottom:1px solid var(--divider-color)}.allocation-row>div:first-child{display:flex;justify-content:space-between;gap:8px;font-size:.74rem}.allocation-track{height:8px;border-radius:8px;background:var(--divider-color);overflow:hidden}.allocation-track i{display:block;height:100%;background:var(--hi-green);border-radius:8px}
        .subtle{color:var(--secondary-text-color);font-size:.72rem;margin:5px 1px 0;line-height:1.45}
        .insights{display:grid;gap:5px}
        .insight{border-radius:9px;padding:7px 9px;border:1px solid var(--divider-color);background:var(--secondary-background-color)}
        .insight-warning{border-left:4px solid var(--hi-amber);background:color-mix(in srgb,var(--hi-amber) 9%,var(--card-background-color))}
        .insight-info{border-left:4px solid var(--hi-blue)}
        .insight-top{display:flex;align-items:center;gap:8px}
        .insight-top strong{font-size:.86rem;flex:1;line-height:1.3}
        .insight-dot{width:8px;height:8px;border-radius:50%;background:var(--hi-blue);flex:none}
        .insight-warning .insight-dot{background:var(--hi-amber)}
        .severity{font-size:.65rem;text-transform:uppercase;letter-spacing:.06em;font-weight:800;color:var(--secondary-text-color)}
        .insight p{font-size:.75rem;line-height:1.35;margin:4px 0 3px}
        .insight small{display:block;color:var(--secondary-text-color);font-size:.73rem;line-height:1.4}
        .empty-insights{padding:8px;border-radius:12px;background:rgba(36,156,112,.1);color:var(--hi-green);font-size:.8rem}

        .heat-flow-summary{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:8px 0 14px}
        .heat-flow-summary>div{background:var(--secondary-background-color);border-radius:10px;padding:10px;min-width:0}
        .heat-flow-summary span{display:block;color:var(--secondary-text-color);font-size:.72rem}
        .heat-flow-summary strong{display:block;font-size:1.05rem;margin-top:3px}
        .heat-flow-scroll{width:100%;overflow:hidden}
        .heat-flow-scroll svg{display:block;width:100%;height:auto;overflow:visible}
        .heat-flow-node{fill:var(--hi-green,#2eaa83)}
        .heat-flow-node.manifold{fill:var(--primary-color)}
        .heat-flow-node.room{fill:var(--accent-color)}
        .heat-flow-label{fill:var(--primary-text-color);font-size:12px;font-weight:600}
        .heat-flow-value{fill:var(--secondary-text-color);font-size:10px}
        .heat-flow-column{fill:var(--secondary-text-color);font-size:9px;font-weight:700;letter-spacing:.7px}
        .subhead{color:var(--secondary-text-color);font-size:.75rem;margin:-4px 0 9px}
        .tab-label{display:inline-flex;align-items:center;gap:6px}
        .learning-answers{display:flex;flex-wrap:wrap;gap:6px;margin-top:9px}.learning-answer{border:1px solid var(--divider-color);border-radius:8px;padding:6px 9px;background:var(--secondary-background-color);color:var(--primary-text-color);cursor:pointer;font-size:.8rem}.learning-answer:hover{border-color:var(--primary-color)}
        .tab-badge{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:#c62828;color:#fff;font-size:.7rem;font-weight:800;line-height:18px}
        @media(min-width:560px){.overview,.detail-grid{grid-template-columns:repeat(3,minmax(0,1fr))}.pumps{grid-template-columns:repeat(2,minmax(0,1fr))}}
      </style>
      <ha-card>
        <div class="hero"><div class="hero-line"><div><h2>${this._esc(this._config.title)}</h2><p>Whole-home heating performance at a glance</p></div><div class="hero-actions"><a class="export-button" href="/api/heating_intelligence/export/${encodeURIComponent(attrs.entry_id || "")}" download="heating-intelligence-model-export.zip" ${attrs.entry_id ? "" : "aria-disabled=\"true\""}>Export model data</a><span class="live-pill">● LIVE MONITORING</span></div></div></div>
        <nav class="tabs" role="tablist" aria-label="Heating Intelligence views">
          <button type="button" class="tab" role="tab" data-view="home" aria-selected="true">Home</button>
          <button type="button" class="tab" role="tab" data-view="overview" aria-selected="false">Analysis</button>
          <button type="button" class="tab" role="tab" data-view="system" aria-selected="false">System</button>
          <button type="button" class="tab" role="tab" data-view="demand" aria-selected="false">Demand</button>
          <button type="button" class="tab" role="tab" data-view="predict" aria-selected="false">Predictions</button>
          <button type="button" class="tab" role="tab" data-view="learning" aria-selected="false"><span class="tab-label">Learning <span class="tab-badge" data-learning-badge ${pendingLearningCount ? "" : "hidden"}>${pendingLearningCount}</span></span></button>
        </nav>
        <div class="simple-home">
          <div class="simple-summary">
            <div class="simple-stat"><span>Rooms heating</span><strong>${attrs.heating_rooms ?? entries.filter(r=>r.demand).length} / ${entries.length}</strong></div>
            <div class="simple-stat"><span>Indoor average</span><strong>${this._fmt(attrs.average_room_temperature)}</strong></div>
            <div class="simple-stat"><span>Pumps running</span><strong>${attrs.running_pumps ?? pumps.filter(p=>p.running).length} / ${pumps.length}</strong></div>
            <div class="simple-stat"><span>Water inlet</span><strong>${this._fmt(attrs.water_temperature)}</strong></div>
          </div>
          <div class="simple-floor-sections">
            <div class="simple-section">
              <div class="simple-heading simple-heading-timer"><span>Downstairs rooms</span><span class="pwm-countdown" data-pwm-timer="ground_floor">${this._pwmCountdownText("ground_floor")}</span></div>
              <div class="simple-room-grid">${roomRenderer(downstairsRooms)}</div>
            </div>
            <div class="simple-section">
              <div class="simple-heading simple-heading-timer"><span>Upstairs rooms</span><span class="pwm-countdown" data-pwm-timer="upstairs">${this._pwmCountdownText("upstairs")}</span></div>
              <div class="simple-room-grid">${roomRenderer(upstairsRooms)}</div>
            </div>
            ${unassignedRooms.length ? `<div class="simple-section"><div class="simple-heading">Other rooms</div><div class="simple-room-grid">${roomRenderer(unassignedRooms)}</div></div>` : ""}
          </div>
          <div class="simple-pump-columns">
            ${["ground_floor","upstairs"].map((id) => {
              const pump = pumpEntries.find(([key]) => key === id)?.[1];
              const label = id === "ground_floor" ? "Downstairs heating pump" : "Upstairs heating pump";
              return `<div class="simple-section pump-floor"><div class="simple-heading">${label}</div>${pump ? `<div class="simple-pump"><strong>${this._esc(pump.name)}</strong><span class="simple-state ${pump.running ? "is-heating" : ""}">${pump.running ? "Running" : "Stopped"}</span><span class="simple-temp">${this._fmt(pump.power, "W", 0)}</span></div>` : '<p class="simple-muted">No pump configured.</p>'}</div>`;
            }).join("")}
          </div>
          ${insights.some(item => item.severity === "warning") ? `<div class="simple-section">
            <div class="simple-heading">Needs attention</div>
            ${insights.filter(item => item.severity === "warning").slice(0,2).map(item => `<div class="simple-alert-row"><strong>${this._esc(item.title)}</strong><span>${this._esc(item.detail)}</span></div>`).join("")}
          </div>` : ""}
        </div>
        <div class="section"><div class="section-title">Whole-house building assessment</div>
          <div class="overview">
            <div class="metric"><span>Profile completeness</span><strong>${attrs.house_assessment?.profile_completeness_percent ?? 0}%</strong><div class="subtle">${attrs.house_assessment?.profile_known_fields ?? 0} / ${attrs.house_assessment?.profile_total_fields ?? 0} characteristics recorded</div></div>
            <div class="metric"><span>Measured thermal performance</span><strong>${this._esc(attrs.house_assessment?.performance_status || "Collecting data")}</strong><div class="subtle">30-day ${this._fmt(attrs.house_assessment?.measured_performance?.heat_loss_u_value_30d, "W/m²K", 3)} · 7-day ${this._fmt(attrs.house_assessment?.measured_performance?.heat_loss_u_value_7d, "W/m²K", 3)}</div></div>
            ${Object.entries(attrs.house_assessment?.sections || {}).map(([key,value]) => `<div class="metric"><span>${this._esc(key.replaceAll("_"," "))}</span><strong>${value.completeness_percent}%</strong><div class="subtle">${value.known_fields} / ${value.total_fields} fields known</div><div class="subtle">Missing: ${(value.missing_fields || []).slice(0,5).map(field => this._esc(field.replaceAll("_"," "))).join(", ") || "None"}</div></div>`).join("")}
            <div class="metric"><span>Room area coverage</span><strong>${this._fmt(attrs.house_assessment?.room_coverage?.configured_room_area_m2, "m²", 1)}</strong><div class="subtle">${attrs.house_assessment?.room_coverage?.rooms_with_area ?? 0} / ${attrs.house_assessment?.room_coverage?.configured_rooms ?? 0} rooms · ${attrs.house_assessment?.room_coverage?.room_area_coverage_percent ?? "—"}%</div></div>
            <div class="metric"><span>Measured room ACH</span><strong>${this._fmt(attrs.house_assessment?.room_coverage?.average_measured_ach, "ACH", 2)}</strong><div class="subtle">${attrs.house_assessment?.room_coverage?.rooms_with_measured_ach ?? 0} / ${attrs.house_assessment?.room_coverage?.configured_rooms ?? 0} rooms · unweighted average</div></div>
            <div class="metric"><span>Configured window area</span><strong>${this._fmt(attrs.house_assessment?.building_characteristics?.total_configured_window_area_m2, "m²", 1)}</strong><div class="subtle">Largest orientation: ${this._esc(attrs.house_assessment?.building_characteristics?.largest_window_orientation || "Not specified")}</div></div>
            <div class="metric"><span>Window area by orientation</span><strong>N ${this._fmt(attrs.house_assessment?.building_characteristics?.window_area_by_orientation_m2?.north, "m²", 1)} · S ${this._fmt(attrs.house_assessment?.building_characteristics?.window_area_by_orientation_m2?.south, "m²", 1)}</strong><div class="subtle">E ${this._fmt(attrs.house_assessment?.building_characteristics?.window_area_by_orientation_m2?.east, "m²", 1)} · W ${this._fmt(attrs.house_assessment?.building_characteristics?.window_area_by_orientation_m2?.west, "m²", 1)}</div></div>
            <div class="metric"><span>Cross-system status</span><strong>${this._esc(attrs.house_assessment?.cross_system_context?.thermal_model_status || "Learning")}</strong><div class="subtle">CO₂: ${this._esc(attrs.house_assessment?.cross_system_context?.indoor_air_quality_status || "Not configured")} · humidity: ${this._esc(attrs.house_assessment?.cross_system_context?.humidity_status || "Not configured")}</div></div>
          </div>
          <div class="subtle">${(attrs.house_assessment?.observations || []).map(item => this._esc(item)).join(" ") || "Complete the optional House assessment in integration settings to add building characteristics."}</div>
          <div class="pumps">${Object.entries(attrs.house_assessment?.building_characteristics || {}).filter(([key,value]) => value !== null && value !== undefined && typeof value !== "object" && key !== "total_configured_window_area_m2" && key !== "largest_window_orientation").map(([key,value]) => `<div class="metric"><span>${this._esc(key.replaceAll("_"," "))}</span><strong>${this._esc(String(value))}</strong></div>`).join("")}</div>
          <div class="subtle">${this._esc(attrs.house_assessment?.interpretation || "")}</div>
          <div class="subtle">Thermal estimate assumptions: boiler efficiency ${this._fmt((attrs.house_assessment?.measurement_assumptions?.boiler_efficiency ?? null) == null ? null : attrs.house_assessment.measurement_assumptions.boiler_efficiency * 100, "%", 0)} · AC heating COP ${this._fmt(attrs.house_assessment?.measurement_assumptions?.ac_heating_cop, "COP", 1)} · envelope area ${this._fmt(attrs.house_assessment?.measurement_assumptions?.envelope_area_m2, "m²", 1)}. Valid completed days: ${attrs.house_assessment?.measurement_assumptions?.valid_days_7d ?? 0}/7 and ${attrs.house_assessment?.measurement_assumptions?.valid_days_30d ?? 0}/30.</div>
        </div>
        <div class="section"><div class="section-title">Whole-house indoor air analysis</div>
          <div class="overview">
            <div class="metric"><span>CO₂ status</span><strong>${this._esc(attrs.indoor_air_quality?.co2?.status || "Not configured")}</strong><div class="subtle">Room avg ${this._fmt(attrs.indoor_air_quality?.co2?.average_ppm, "ppm", 0)} · highest ${this._fmt(attrs.indoor_air_quality?.co2?.highest_room?.ppm, "ppm", 0)}</div></div>
            <div class="metric"><span>CO₂ coverage</span><strong>${attrs.indoor_air_quality?.co2?.rooms_with_readings ?? 0} / ${attrs.indoor_air_quality?.co2?.configured_rooms ?? 0} rooms</strong><div class="subtle">${attrs.indoor_air_quality?.co2?.coverage_percent ?? "—"}% with live readings</div></div>
            <div class="metric"><span>Humidity status</span><strong>${this._esc(attrs.indoor_air_quality?.humidity?.status || "Not configured")}</strong><div class="subtle">Room avg ${this._fmt(attrs.indoor_air_quality?.humidity?.average_percent, "%", 1)} · range ${this._fmt(attrs.indoor_air_quality?.humidity?.lowest_percent, "%", 1)}–${this._fmt(attrs.indoor_air_quality?.humidity?.highest_percent, "%", 1)}</div></div>
            <div class="metric"><span>Humidity coverage</span><strong>${attrs.indoor_air_quality?.humidity?.rooms_with_readings ?? 0} / ${attrs.indoor_air_quality?.humidity?.configured_rooms ?? 0} rooms</strong><div class="subtle">${attrs.indoor_air_quality?.humidity?.coverage_percent ?? "—"}% with live readings</div></div>
          </div>
          <div class="subtle">${(attrs.indoor_air_quality?.observations || []).map(item => this._esc(item)).join(" ")}</div>
          <div class="subtle">Rooms at or above 1200 ppm CO₂: ${(attrs.indoor_air_quality?.co2?.rooms_requiring_ventilation_attention || []).map(item => this._esc(item.name) + " (" + this._fmt(item.co2_ppm, "ppm", 0) + ")").join(", ") || "None"}</div>
          <div class="pumps">${Object.entries(attrs.indoor_air_quality?.by_floor || {}).map(([floor,value]) => `<div class="metric"><span>${this._esc(floor.replaceAll("_"," "))}</span><strong>CO₂ ${this._fmt(value.average_co2_ppm, "ppm", 0)} · humidity ${this._fmt(value.average_humidity_percent, "%", 1)} · ACH ${this._fmt(value.average_measured_ach, "ACH", 2)}</strong><div class="subtle">CO₂ readings: ${value.co2_rooms_with_readings ?? 0} · humidity readings: ${value.humidity_rooms_with_readings ?? 0} · ACH measurements: ${value.measured_ach_rooms ?? 0} · highest CO₂: ${this._fmt(value.highest_co2_ppm, "ppm", 0)}</div></div>`).join("")}</div>
          <div class="subtle">${this._esc(attrs.indoor_air_quality?.interpretation || "")}</div>
        </div>
        <div class="section"><div class="section-title">Self-learning thermal model</div>
          <div class="overview">
            <div class="metric"><span>Model status</span><strong>${this._esc(attrs.thermal_model?.status || "Learning")}</strong></div>
            <div class="metric"><span>Rooms modelled</span><strong>${attrs.thermal_model?.rooms_modelled ?? 0} / ${entries.length}</strong></div>
            <div class="metric"><span>Rooms forecastable now</span><strong>${attrs.thermal_model?.rooms_forecastable ?? 0} / ${entries.length}</strong></div>
            <div class="metric"><span>Average confidence</span><strong>${this._fmt(attrs.thermal_model?.average_confidence, "%", 0)}</strong></div>
            <div class="metric"><span>AC heating filter</span><strong>${this._esc(attrs.thermal_model?.ac_heating_filter || "Not configured")}</strong><div class="subtle">Intervals above 50 W, or unavailable configured power, are excluded.</div></div>
            <div class="metric"><span>Whole-house heat-loss coefficient</span><strong>${this._fmt(attrs.thermal_model?.whole_house_observed_performance?.heat_loss_coefficient_w_k, "W/K", 1)}</strong><div class="subtle">Measured energy/temperature estimate</div></div>
            <div class="metric"><span>30-day heat-loss estimate</span><strong>${this._fmt(attrs.thermal_model?.whole_house_observed_performance?.heat_loss_u_value_30d, "W/m²K", 3)}</strong><div class="subtle">Weather model: ${this._esc(attrs.thermal_model?.whole_house_observed_performance?.weather_normalised_status || "collecting data")}</div></div>
          </div>
          <div class="pumps">
            ${Object.entries(attrs.thermal_model?.room_models || {}).map(([id,model]) => {
              const room = rooms[id] || {};
              return `<div class="metric"><span>${this._esc(room.name || id)} · ${this._esc(model.mode || "—")} · ${this._esc(({available:"Available",learning:"Learning",window_open:"Window open",window_contact_not_configured:"Window contact not configured",window_state_unknown:"Window contact unavailable",external_heat_filter_active:"AC active or unverified",demand_state_unknown:"Demand state unavailable",waiting_for_temperature:"Waiting for temperature"})[model.status] || model.status || "Learning")}</span><strong>${this._fmt(model.trend_c_per_hour, "°C/h", 3)} · ${model.confidence ?? 0}% confidence</strong><div class="subtle">Heating: ${this._fmt(model.heating?.rate_c_per_hour, "°C/h", 3)} (${model.heating?.valid_intervals ?? 0} intervals) · coasting: ${this._fmt(model.coasting?.rate_c_per_hour, "°C/h", 3)} (${model.coasting?.valid_intervals ?? 0} intervals)</div><div class="subtle">Learned forecast · 1h ${this._fmt(model.forecasts?.["1h"]?.temperature_c)} · 3h ${this._fmt(model.forecasts?.["3h"]?.temperature_c)} · 6h ${this._fmt(model.forecasts?.["6h"]?.temperature_c)} · 12h ${this._fmt(model.forecasts?.["12h"]?.temperature_c)}</div><div class="subtle">${this._esc(model.note || "")}</div></div>`;
            }).join("") || '<p class="subtle">The model starts learning from retained room-temperature history.</p>'}
          </div>
          <div class="subtle">${this._esc(attrs.thermal_model?.interpretation || "")}</div>
          <div class="subsection-title">Multi-zone physical model</div>
          <div class="overview">
            <div class="metric"><span>Observation mapping</span><strong>${this._esc(attrs.thermal_model?.multi_zone?.status || "Waiting")}</strong></div>
            <div class="metric"><span>Simulation</span><strong>${this._esc(attrs.thermal_model?.multi_zone?.simulation_status || "Not available")}</strong></div>
            <div class="metric"><span>Room temperature coverage</span><strong>${attrs.thermal_model?.multi_zone?.coverage?.rooms_with_temperature ?? 0} / ${attrs.thermal_model?.multi_zone?.coverage?.configured_rooms ?? 0}</strong></div>
            <div class="metric"><span>CO₂ / humidity / ACH</span><strong>${attrs.thermal_model?.multi_zone?.coverage?.rooms_with_co2 ?? 0} / ${attrs.thermal_model?.multi_zone?.coverage?.rooms_with_humidity ?? 0} / ${attrs.thermal_model?.multi_zone?.coverage?.rooms_with_ach ?? 0} rooms</strong></div>
            <div class="metric"><span>UFH floor observations</span><strong>${attrs.thermal_model?.multi_zone?.coverage?.ufh_floor_nodes ?? 0}</strong></div>
            <div class="metric"><span>Ventilation paths identified</span><strong>${attrs.thermal_model?.multi_zone?.ventilation_paths?.length ?? 0}</strong><div class="subtle">${attrs.thermal_model?.multi_zone?.coverage?.rooms_with_volume_and_ach ?? 0} rooms with volume + ACH</div></div>
            <div class="metric"><span>Water supply / return</span><strong>${this._fmt(attrs.thermal_model?.multi_zone?.plant?.supply_water_temperature_c)} / ${this._fmt(attrs.thermal_model?.multi_zone?.plant?.return_water_temperature_c)}</strong></div>
          </div>
          <div class="subtle">Room response evidence: ${Object.values(attrs.thermal_model?.multi_zone?.nodes || {}).filter(node => node.kind === "room_air" && node.thermal_response_evidence?.status === "observed_response_available").length} / ${attrs.thermal_model?.multi_zone?.coverage?.configured_rooms ?? 0} rooms have learned heating/coasting rates.</div>
          <div class="subtle">${Object.entries(attrs.thermal_model?.multi_zone?.nodes || {}).filter(([id, node]) => node.kind === "room_air" && node.thermal_response_evidence?.status === "observed_response_available").map(([id, node]) => `${this._esc(node.name || id)}: heat ${this._fmt(node.thermal_response_evidence.heating_rate_c_per_hour, "°C/h", 2)} · coast ${this._fmt(node.thermal_response_evidence.coasting_rate_c_per_hour, "°C/h", 2)} · confidence ${Math.max(node.thermal_response_evidence.heating_confidence || 0, node.thermal_response_evidence.coasting_confidence || 0)}%`).join(" | ") || "Collecting clean room response history."}</div>
          <div class="subtle">Thermal capacities awaiting identification: ${(attrs.thermal_model?.multi_zone?.missing_parameters?.thermal_capacities || []).map(id => this._esc(id)).join(", ") || "None"}.</div>
          <div class="subtle">Room envelope/inter-zone links awaiting calibration: ${(attrs.thermal_model?.multi_zone?.missing_parameters?.room_envelope_and_interzone_conductances || []).map(id => this._esc(id)).join(", ") || "None"}.</div>
          <div class="subtle">${this._esc(attrs.thermal_model?.multi_zone?.plant?.note || "Plant telemetry is observational; heat output is not inferred from pump electricity.")}</div>
          <div class="subtle">Solar / internal gains: ${this._esc(attrs.thermal_model?.multi_zone?.gain_context?.status || "Not assessed")} · radiation ${this._fmt(attrs.thermal_model?.multi_zone?.gain_context?.solar_radiation_w_m2, "W/m²", 0)} · ${this._esc(attrs.thermal_model?.multi_zone?.gain_context?.note || "")}</div>
          <div class="subsection-title">Exploratory room + UFH slab model</div>
          <div class="subtle">Forecasts are withheld when only air's sensible heat capacity is available; that lower bound causes unrealistically rapid cooling and is not an effective room capacity.</div>
          <div class="pumps">${Object.entries(attrs.predictive_forecast?.rooms || {}).map(([id, item]) => {
            const room = rooms[id] || {}; const slab = item.ufh_slab || {};
            const air = item.forecast || []; const floor = slab.forecast || [];
            const live = item.initial_temperature_c;
            const airSummary = air.length
              ? `Now ${this._fmt(live)} → 1h ${this._fmt(air.find(x => x.hours === 1)?.temperature_c)}`
              : `Live air ${this._fmt(live)} · forecast withheld`;
            const detail = air.length
              ? `3h air ${this._fmt(air.find(x => x.hours === 3)?.temperature_c)} · slab ${this._fmt(floor.find(x => x.hours === 3)?.temperature_c)} · input ${this._fmt(item.heat_input_w, "W", 0)}`
              : this._esc(item.status || "Waiting for identified room capacity");
            return `<div class="metric"><span>${this._esc(room.name || id)} · ${this._esc(item.status || "waiting")}</span><strong>${airSummary} · slab ${this._fmt(floor.find(x => x.hours === 1)?.temperature_c)}</strong><div class="subtle">${detail}</div><div class="subtle">${this._esc(item.capacity_basis || "effective room capacity not identified")} · ${this._esc(slab.capacity_basis || "slab prior unavailable")}</div></div>`;
          }).join("") || '<p class="subtle">Waiting for the coupled room/slab forecast payload.</p>'}</div>
          <div class="subsection-title">Window ventilation and heat loss</div>
          <div class="overview"><div class="metric"><span>Ventilation analysis</span><strong>${this._esc(attrs.ventilation_learning?.status || "Waiting for Recorder events")}</strong></div><div class="metric"><span>Rooms with ACH candidates</span><strong>${attrs.ventilation_learning?.rooms_with_ach_candidates ?? 0} / ${attrs.ventilation_learning?.rooms_configured ?? 0}</strong></div></div>
          <div class="overview"><div class="metric"><span>Retrospective window events</span><strong>${attrs.ventilation_learning?.window_events_detected ?? 0}</strong></div><div class="metric"><span>Rooms with CO₂ ACH fits</span><strong>${attrs.ventilation_learning?.rooms_with_ach_estimates ?? 0} / ${attrs.ventilation_learning?.rooms_configured ?? 0}</strong></div></div>
          <div class="pumps">${Object.entries(attrs.ventilation_learning?.rooms || {}).map(([id, item]) => {
            const room = rooms[id] || {};
            const events = item.events || [];
            return `<div class="metric"><span>${this._esc(room.name || id)} · ${this._esc(item.status || "waiting")}</span><strong>Median open-window ACH ${this._fmt(item.median_open_window_ach, "h⁻¹", 2)} · ${item.window_event_count ?? 0} events</strong><div class="subtle">Room volume ${this._fmt(item.room_volume_m3, "m³", 1)} · estimated event loss ${this._fmt(item.total_estimated_window_ventilation_heat_loss_wh, "Wh", 1)}</div>${events.slice(-3).reverse().map(event => `<div class="subtle">${new Date(event.opened_at).toLocaleString()} · open ${this._fmt(event.window_open_minutes, "min", 1)} · ACH ${this._fmt(event.co2_fit?.ach, "h⁻¹", 2)} · loss ${this._fmt(event.estimated_event_heat_loss_wh, "Wh", 1)} · temp update lag ${this._fmt(event.temperature_sensor_update_lag_minutes, "min", 0)} · RH update lag ${this._fmt(event.humidity_sensor_update_lag_minutes, "min", 0)}</div>`).join("")}<div class="subtle">${this._esc((item.limitations || []).join(" "))}</div></div>`;
          }).join("") || '<p class="subtle">No complete window open/close events yet. CO₂ is evaluated during the confirmed open interval; delayed temperature/humidity readings are joined by their own timestamps.</p>'}</div>
          <div class="subsection-title">Attic thermal network</div>
          <div class="overview">
            <div class="metric"><span>Attic-floor path status</span><strong>${this._esc(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.attic_floor_status || "Not assessed")}</strong></div>
            <div class="metric"><span>Room attic conductance</span><strong>${this._fmt(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.attic_floor_room_conductance_sum_w_per_k, "W/K", 2)}</strong><div class="subtle">Configured room shares</div></div>
            <div class="metric"><span>Whole attic-floor conductance</span><strong>${this._fmt(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.attic_floor_total_conductance_w_per_k, "W/K", 2)}</strong><div class="subtle">${this._fmt(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.attic_floor_area_m2, "m²", 1)} · U ${this._fmt(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.attic_floor_u_value_w_m2k, "W/m²K", 3)}</div></div>
            <div class="metric"><span>Attic-to-outdoor roof path</span><strong>${this._esc(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.roof_status || "Not assessed")}</strong><div class="subtle">${this._fmt(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.roof_conductance_w_per_k, "W/K", 2)} · area ${this._fmt(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.roof_area_m2, "m²", 1)}</div></div>
            <div class="metric"><span>Upstairs room coverage</span><strong>${attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.upstairs_rooms_with_attic_conductance ?? 0} / ${attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.upstairs_rooms_configured ?? 0}</strong></div>
            <div class="metric"><span>Conductive / ventilation paths</span><strong>${attrs.thermal_model?.multi_zone?.network_diagnostics?.configured_conductive_paths ?? 0} / ${attrs.thermal_model?.multi_zone?.network_diagnostics?.configured_ventilation_paths ?? 0}</strong><div class="subtle">Pending ${attrs.thermal_model?.multi_zone?.network_diagnostics?.pending_paths ?? 0} · unresolved ${attrs.thermal_model?.multi_zone?.network_diagnostics?.unresolved_room_paths ?? 0}</div></div>
          </div>
          <div class="subtle">Rooms missing attic-floor conductance: ${(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.rooms_missing_attic_conductance || []).map(id => this._esc(id)).join(", ") || "None"}.</div>
          <div class="subtle">Attic-floor share check: ${this._esc(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.attic_floor_total_match_status || "Not assessed")} · ${this._esc(attrs.thermal_model?.multi_zone?.attic_thermal_diagnostics?.note || "")}</div>
          <div class="subsection-title">Multi-zone historical holdout replay</div>
          <div class="overview">
            <div class="metric"><span>Replay status</span><strong>${this._esc(attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.status || "Waiting for Recorder analysis")}</strong></div>
            <div class="metric"><span>Eligible holdout intervals</span><strong>${attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.eligible_intervals ?? 0}</strong><div class="subtle">Segments initialized ${attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.reinitialized_segments ?? 0}</div></div>
            <div class="metric"><span>Coupled replay MAE</span><strong>${this._fmt(attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.aggregate_mae_c, "°C", 3)}</strong></div>
            <div class="metric"><span>Persistence baseline MAE</span><strong>${this._fmt(attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.persistence_baseline_mae_c, "°C", 3)}</strong></div>
            <div class="metric"><span>Attic boundary used</span><strong>${attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.attic_boundary_used ? "Yes" : "No"}</strong></div>
            <div class="metric"><span>Improved over persistence</span><strong>${attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.improved_over_persistence == null ? "—" : attrs.thermal_model.historical_validation.multi_zone_historical_replay.improved_over_persistence ? "Yes" : "No"}</strong></div>
          </div>
          <div class="pumps">${Object.entries(attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.rooms || {}).map(([id, item]) => {
            const room = rooms[id] || {};
            return `<div class="metric"><span>${this._esc(room.name || id)} · ${item.sample_count ?? 0} samples</span><strong>${this._fmt(item.mae_c, "°C", 3)} MAE · bias ${this._fmt(item.bias_c, "°C", 3)}</strong><div class="subtle">Persistence MAE ${this._fmt(item.persistence_baseline_mae_c, "°C", 3)} · improved ${item.improved_over_persistence == null ? "—" : item.improved_over_persistence ? "yes" : "no"}</div></div>`;
          }).join("") || '<p class="subtle">Waiting for enough clean, held-out coasting history across all configured rooms.</p>'}</div>
          <div class="subtle">${this._esc(attrs.thermal_model?.historical_validation?.multi_zone_historical_replay?.interpretation || "The replay is a normalized response diagnostic, not an absolute physical RC simulation.")}</div>
          <div class="subtle">Network blockers: ${(attrs.thermal_model?.multi_zone?.network_diagnostics?.simulation_blockers || []).map(item => this._esc(item.replaceAll("_", " "))).join(", ") || "None"}.</div>

        </div>
        <div class="section"><div class="section-title">Recorder history & calibration</div>
          <div class="overview">
            <div class="metric"><span>Recorder status</span><strong>${this._esc(attrs.thermal_model?.historical_validation?.status || "Waiting")}</strong></div>
            <div class="metric"><span>Historical data points</span><strong>${attrs.thermal_model?.historical_validation?.total_samples ?? 0}</strong></div>
            <div class="metric"><span>Entities with history</span><strong>${attrs.thermal_model?.historical_validation?.entities_with_history ?? 0} / ${attrs.thermal_model?.historical_validation?.entity_count ?? 0}</strong></div>
            <div class="metric"><span>Lookback window</span><strong>${this._fmt(attrs.thermal_model?.historical_validation?.window_hours, "h", 0)}</strong></div>
            <div class="metric"><span>Rooms with usable response data</span><strong>${Object.values(attrs.thermal_model?.historical_validation?.room_response || {}).filter(item => item.heating?.status === "available" || item.coasting?.status === "available").length}</strong></div>
          </div>
          <div class="subtle">${this._esc(attrs.thermal_model?.historical_validation?.note || "Recorder history is queried locally every six hours; raw samples remain in Home Assistant.")}</div>
          <div class="subtle">${Object.entries(attrs.thermal_model?.historical_validation?.room_response || {}).map(([id, item]) => {
            const room = (attrs.rooms || {})[id] || {};
            return `${this._esc(room.name || id)}: heat ${this._fmt(item.heating?.rate_c_per_hour, "°C/h", 2)} (${item.heating?.valid_intervals || 0} intervals) · coast ${this._fmt(item.coasting?.rate_c_per_hour, "°C/h", 2)} (${item.coasting?.valid_intervals || 0} intervals)`;
          }).join(" | ") || "Waiting for sufficient clean Recorder intervals."}</div>
          <div class="subtle">This is a coverage summary of Home Assistant Recorder history, not a copy of raw history. The physical multi-zone model remains uncalibrated until its missing thermal capacities and conductances are identified.</div>
        </div>
        <div class="section"><div class="section-title">Today's heating activity</div>
          <div class="overview">
            <div class="metric"><span>Pump energy today</span><strong>${this._fmt(attrs.daily_heating?.pump_energy_kwh, "kWh", 3)}</strong></div>
            <div class="metric"><span>Pump runtime today</span><strong>${this._fmt((attrs.daily_heating?.pump_runtime_seconds ?? 0) / 3600, "h", 2)}</strong></div>
            <div class="metric"><span>Pump cycles today</span><strong>${attrs.daily_heating?.pump_cycles ?? 0}</strong></div>
          </div>
          <div class="subtle">Daily totals reset at local midnight. Runtime is accumulated from valid running-state observations.</div>
        </div>
        <div class="section"><div class="section-title">Whole-house efficiency ${this._info("Whole-house efficiency",this._metricHelp("Whole-house efficiency"))}</div>
          <div class="overview">
            <div class="metric"><span>Outdoor temperature</span><strong>${this._fmt(attrs.efficiency?.outdoor_temperature)}</strong></div>
            <div class="metric"><span>Indoor–outdoor ΔT ${this._info("Indoor–outdoor ΔT", this._metricHelp("Indoor–outdoor ΔT"))}</span><strong>${this._fmt(attrs.efficiency?.delta_t_average)}</strong></div>
            <div class="metric"><span>Solar radiation average ${this._info("Solar radiation average", this._metricHelp("Solar radiation average"))}</span><strong>${this._fmt(attrs.efficiency?.solar_radiation_average, "W/m²", 0)}</strong></div>
            <div class="metric"><span>Heating degree days ${this._info("Heating degree days", this._metricHelp("Heating degree days"))}</span><strong>${this._fmt(attrs.efficiency?.heating_degree_days, "°C·d", 2)}</strong></div>
            <div class="metric"><span>Gas energy today</span><strong>${this._fmt(attrs.efficiency?.gas_energy_today_kwh, "kWh", 2)}</strong></div>
            <div class="metric"><span>Electricity today</span><strong>${this._fmt(attrs.efficiency?.electricity_energy_today_kwh, "kWh", 2)}</strong></div>
            <div class="metric"><span>Downstairs pump electricity</span><strong>${this._fmt(attrs.efficiency?.electricity_ground_floor_today_kwh, "kWh", 3)} · ${this._fmt(attrs.efficiency?.electricity_ground_floor_share_percent, "%", 1)}</strong></div>
            <div class="metric"><span>Upstairs pump electricity</span><strong>${this._fmt(attrs.efficiency?.electricity_upstairs_today_kwh, "kWh", 3)} · ${this._fmt(attrs.efficiency?.electricity_upstairs_share_percent, "%", 1)}</strong></div>
            <div class="metric"><span>Boiler pump electricity</span><strong>${this._fmt(attrs.efficiency?.electricity_boiler_today_kwh, "kWh", 3)} · ${this._fmt(attrs.efficiency?.electricity_boiler_share_percent, "%", 1)}</strong></div>
            <div class="metric"><span>Gas energy per degree day ${this._info("Gas energy per degree day", this._metricHelp("Gas energy per degree day"))}</span><strong>${this._fmt(attrs.efficiency?.gas_kwh_per_degree_day, "kWh/°C·d", 2)}</strong></div>
          </div>
          <div class="subtle">Gas correlation · HDD: ${attrs.efficiency?.gas_hdd_correlation ?? "—"} · ΔT: ${attrs.efficiency?.gas_delta_t_correlation ?? "—"} · solar: ${attrs.efficiency?.gas_solar_correlation ?? "—"}</div>
          <div class="subtle">Electricity correlation · HDD: ${attrs.efficiency?.electricity_hdd_correlation ?? "—"} · ΔT: ${attrs.efficiency?.electricity_delta_t_correlation ?? "—"} · solar: ${attrs.efficiency?.electricity_solar_correlation ?? "—"} · days sampled: ${attrs.efficiency?.days_with_data ?? 0}</div>
        </div>
        <div class="section"><div class="section-title">Heating-water analysis</div>
          <div class="overview">
            <div class="metric"><span>Flow / supply</span><strong>${this._fmt(attrs.advanced_heating?.water?.flow_temperature_c)}</strong></div>
            <div class="metric"><span>Return</span><strong>${this._fmt(attrs.advanced_heating?.water?.return_temperature_c)}</strong></div>
            <div class="metric"><span>Water-side ΔT</span><strong>${this._fmt(attrs.advanced_heating?.water?.water_delta_t_c)}</strong></div>
            <div class="metric"><span>24h average ΔT</span><strong>${this._fmt(attrs.advanced_heating?.water?.average_delta_t_24h_c)}</strong></div>
            <div class="metric"><span>24h min / max ΔT</span><strong>${this._fmt(attrs.advanced_heating?.water?.minimum_delta_t_24h_c)} / ${this._fmt(attrs.advanced_heating?.water?.maximum_delta_t_24h_c)}</strong></div>
            <div class="metric"><span>Samples (24h)</span><strong>${attrs.advanced_heating?.water?.samples_24h ?? 0}</strong></div>
          </div>
          <div class="subtle">Flow temperature uses the existing heating-water inlet sensor. Configure a return-water sensor in Global settings to calculate water-side ΔT. Values are observational; no target range is assumed.</div>
        </div>
        <div class="section"><div class="section-title">Solar contribution analysis</div>
          <div class="overview">
            <div class="metric"><span>Model status</span><strong>${this._esc(attrs.advanced_heating?.solar?.status || "Collecting data")}</strong></div>
            <div class="metric"><span>Days analysed</span><strong>${attrs.advanced_heating?.solar?.days_used ?? 0}</strong></div>
            <div class="metric"><span>Solar / gas-per-HDD correlation</span><strong>${attrs.advanced_heating?.solar?.solar_vs_weather_normalised_gas_correlation ?? "—"}</strong></div>
            <div class="metric"><span>Low-solar gas / HDD</span><strong>${this._fmt(attrs.advanced_heating?.solar?.low_solar_gas_per_hdd, "kWh/°C·d", 2)}</strong></div>
            <div class="metric"><span>High-solar gas / HDD</span><strong>${this._fmt(attrs.advanced_heating?.solar?.high_solar_gas_per_hdd, "kWh/°C·d", 2)}</strong></div>
            <div class="metric"><span>High-solar difference</span><strong>${this._fmt(attrs.advanced_heating?.solar?.high_solar_reduction_percent, "%", 1)}</strong></div>
          </div>
          <div class="subtle">${this._esc(attrs.advanced_heating?.solar?.note || "At least 10 valid daily observations are required.")}</div>
        </div>
        <div class="section"><div class="section-title">Forecast validation</div>
          <div class="overview">
            ${[1,3,6,12].map(h => { const v=attrs.advanced_heating?.forecast_validation?.[String(h)]||{}; return `<div class="metric"><span>${h}h forecast · samples ${v.sample_count ?? 0}</span><strong>${this._fmt(v.mae_c, "°C", 2)} MAE</strong></div>`; }).join("")}
          </div>
          <div class="subtle">Mean absolute error compares stored room-temperature forecasts with later measured temperatures near each forecast horizon. Accuracy becomes meaningful only after enough forecasts have matured.</div>
        </div>
        <div class="section"><div class="section-title">Seasonal and monthly trends</div>
          <div class="pumps">
            ${Object.entries(attrs.advanced_heating?.seasonal?.months || {}).slice(-12).map(([month,v]) => `<div class="metric"><span>${this._esc(month)} · ${v.days} days</span><strong>Gas ${this._fmt(v.gas_kwh,"kWh",1)} · electricity ${this._fmt(v.electricity_kwh,"kWh",1)}</strong><div class="subtle">Heating degree days: ${this._fmt(v.hdd,"°C·d",1)}</div></div>`).join("") || '<p class="subtle">Monthly history is building up.</p>'}
          </div>
        </div>
        <div class="section"><div class="section-title">Advanced heating anomalies</div>
          <div class="insights">
            ${(attrs.advanced_heating?.anomalies || []).map(item => `<article class="insight ${item.severity === "warning" ? "insight-warning" : "insight-info"}"><div class="insight-top"><strong>${this._esc(item.title)}</strong><span class="severity">${this._esc(item.severity)}</span></div><p>${this._esc(item.detail)}</p></article>`).join("") || '<div class="empty-insights">No additional water or robust-baseline anomalies detected.</div>'}
          </div>
        </div>
        <div class="section"><div class="section-title">Operational insights</div><div class="subhead">Rule-based observations · diagnostic guidance, not automatic fault detection</div><div class="insights">${insightCards}</div></div>
        <div class="section"><div class="section-title">Pump synchronisation</div>
          <div class="metric"><span>Latest result</span><strong class="${syncClass}">${this._esc(syncLabel)}</strong>
            <div class="subtle">Mismatches: ${sync.mismatch_count ?? 0} · Allowed start difference: ${sync.tolerance_seconds ?? 60}s</div>
          </div>
        </div>
        <div class="section"><div class="section-title">Manifold pumps</div><div class="pumps">${pumpCards || '<p class="subtle">Configure pump sensors in integration settings.</p>'}</div></div>
        <div class="section"><div class="section-title">Demand ↔ pump correlation</div>
          <div class="pumps">
            ${["ground_floor","upstairs"].map((id) => {
              const f = attrs.floor_analysis?.[id] || {};
              const label = id === "ground_floor" ? "Downstairs" : "Upstairs";
              const status = ({demand_without_pump:"Demand, pump stopped",pump_without_demand:"Pump running, no demand",demand_and_pump:"Demand and pump running",idle:"Idle"})[f.demand_pump_state] || "No data";
              const cls = f.demand_pump_state === "demand_without_pump" ? "warning" : f.demand_pump_state === "demand_and_pump" ? "active" : "";
              return `<div class="metric"><span>${label} · ${f.active_rooms ?? 0} rooms requesting</span><strong class="${cls}">${status}</strong><div class="subtle">Demand time today: ${this._fmt(f.demand_hours_today, "h", 2)} · Pump: ${f.pump_running ? "Running" : "Stopped"} · ${this._fmt(f.pump_power_w, "W")}</div></div>`;
            }).join("")}
          </div>
        </div>
        <div class="section"><div class="section-title">Floor thermal performance</div>
          <div class="subtle">Area-weighted room observations. Only rooms with configured surface area and valid readings contribute to each weighted metric.</div>
          <div class="overview">
            ${["ground_floor","upstairs"].map((id) => {
              const f = attrs.floor_performance?.[id] || {};
              const label = id === "ground_floor" ? "Downstairs" : "Upstairs";
              return '<div class="metric"><span>' + label + ' · ' + (f.room_count ?? 0) + ' rooms</span><strong>' + this._fmt(f.configured_area_m2, "m²", 1) + ' · ' + (f.rooms_with_area_percent ?? 0) + '% rooms with area</strong><div class="subtle">Area-weighted temperature: ' + this._fmt(f.area_weighted_temperature_c) + ' · cooling: ' + this._fmt(f.area_weighted_cooling_c_per_hour, "°C/h", 2) + ' · heating response: ' + this._fmt(f.area_weighted_heating_response_minutes, "min", 0) + ' · demand: ' + this._fmt(f.area_weighted_demand_hours_today, "h", 1) + '</div></div>';
            }).join("")}
          </div>
        </div>
        <div class="section"><div class="section-title">Historical comparisons ${this._info("Historical comparisons","Compares the latest seven completed days with the preceding seven completed days. Percentage change is descriptive and is not weather-adjusted unless the weather-normalised series is available. Only the last 30 daily records are currently retained in the overview payload.")}</div><div class="section-content"><div class="comparison-heading">Latest 7 days vs preceding 7 days</div>${this._historyComparisons(attrs.energy_history)}</div></div>
        <div class="section"><div class="section-title">Energy history</div>${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"active_flow_l_min",label:"Active configured flow"}],"Hydraulic flow","L/min")}${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"modulation",label:"Boiler modulation"}],"Boiler modulation","%")}${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"modulation_output_kw",label:"Modulation-estimated output"}],"Boiler output from modulation","kW")}${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"modulation_calibrated_output_kw",label:"Gas-calibrated modulation output"}],"Calibrated boiler output","kW")}${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"burner_on",label:"Burner on (1) / off (0)"}],"Burner activity","state")}${this._energyChart(attrs.energy_history,this._systemRange||720)}</div>
        <div class="section"><div class="section-title">Weather-normalised efficiency</div>
          <div class="overview">
            <div class="metric"><span>Model status</span><strong>${this._esc(attrs.efficiency?.weather_normalised?.status || "collecting data")}</strong></div>
            <div class="metric"><span>Completed days used</span><strong>${attrs.efficiency?.weather_normalised?.days_used ?? 0} / ${attrs.efficiency?.weather_normalised?.minimum_days ?? 21}</strong></div>
            <div class="metric"><span>Reference gas use</span><strong>${this._fmt(attrs.efficiency?.weather_normalised?.reference_expected_gas_kwh, "kWh", 1)}</strong></div>
          </div>
          <div class="subtle">${this._esc(attrs.efficiency?.weather_normalised?.note || "Collecting weather and energy history.")}</div>
          <div class="pumps">
            ${(attrs.efficiency?.weather_normalised?.recent_days || []).slice(-7).map((d) => '<div class="metric"><span>' + this._esc(d.date) + '</span><strong>Actual ' + this._fmt(d.actual_gas_kwh, "kWh", 1) + ' · normalised ' + this._fmt(d.weather_normalised_gas_kwh, "kWh", 1) + '</strong><div class="subtle">Weather model expected ' + this._fmt(d.weather_expected_gas_kwh, "kWh", 1) + ' · deviation ' + this._fmt(d.weather_effect_percent, "%", 1) + '</div></div>').join("") || '<p class="subtle">At least 21 complete days with gas, outdoor temperature, ΔT and solar data are required.</p>'}
          </div>
        </div>
        <div class="section"><div class="section-title">Weekly room-demand heatmap ${this._info("Weekly room-demand heatmap","Each cell represents one hour of the day. Darker green means more minutes with a recorded heating-demand cycle during that hour. It uses stored demand-cycle start/end times; missing history is not interpreted as zero demand.")}</div><div class="section-content"><div class="subtle">Demand minutes by room, day and hour. Select a cell to inspect its time and duration.</div>${this._demandHeatmap(entries)}</div></div>
        <div class="section"><div class="section-title">Envelope heat-flow balance</div><div class="section-content">${this._houseBoundaryPanel(entries)}</div></div>
        <div class="section"><div class="section-title">UFH circuit flow</div><div class="subtle">Live circuit status and configured flow values, grouped by manifold.</div><div class="section-content">${this._ufhCircuitFlow(attrs.ufh_hydraulics)}</div></div>
        <div class="section"><div class="section-title">Demand timeline</div><div class="subtle">Recent room demand cycles. Blue shows completed cycles; green shows an ongoing request.</div><div class="demand-controls"><button data-hours="2" aria-pressed="${(this._demandHours||4)===2}">2 hours</button><button data-hours="4" aria-pressed="${(this._demandHours||4)===4}">4 hours</button><button data-hours="12" aria-pressed="${(this._demandHours||4)===12}">12 hours</button></div><div class="demand-timeline">${this._demandTimeline(entries,this._demandHours||4)}</div><div class="subtle">Demand means the configured source is available, regardless of its on/off value. Select a cycle to inspect its timing and duration.</div></div><div class="section"><div class="section-title">Instant power - modulation</div><div class="section-content">${this._modulationHeatFlowSankey(attrs.boiler_energy_experiment,attrs.ufh_hydraulics,rooms)}</div></div>
        <div class="section"><div class="section-title">Daily energy - modulation</div><div class="section-content">${this._modulationPeriodSankey(attrs.boiler_energy_experiment,rooms,"daily")}</div></div>
        <div class="section"><div class="section-title">Daily energy - gas reconciled</div><div class="section-content">${this._gasReconciledPeriodSankey(attrs.boiler_energy_experiment,rooms,"daily")}</div></div>
        <div class="section"><div class="section-title">Weekly energy - modulation</div><div class="section-content">${this._modulationPeriodSankey(attrs.boiler_energy_experiment,rooms,"weekly")}</div></div>
        <div class="section"><div class="section-title">Weekly energy - gas reconciled</div><div class="section-content">${this._gasReconciledPeriodSankey(attrs.boiler_energy_experiment,rooms,"weekly")}</div></div>
        <div class="section"><div class="section-title">Monthly energy - modulation</div><div class="section-content">${this._modulationPeriodSankey(attrs.boiler_energy_experiment,rooms,"monthly")}</div></div>
        <div class="section"><div class="section-title">Monthly energy - gas reconciled</div><div class="section-content">${this._gasReconciledPeriodSankey(attrs.boiler_energy_experiment,rooms,"monthly")}</div></div>
        <div class="section"><div class="section-title">Seasonal energy - modulation</div><div class="section-content">${this._modulationPeriodSankey(attrs.boiler_energy_experiment,rooms,"season")}</div></div>
        <div class="section"><div class="section-title">Seasonal energy - gas reconciled</div><div class="section-content">${this._gasReconciledPeriodSankey(attrs.boiler_energy_experiment,rooms,"season")}</div></div>
        <div class="section"><div class="section-title">System trends</div><div class="section-content"><div class="system-ranges"><button data-system-range="24" aria-pressed="${(this._systemRange||24)===24}">24h</button><button data-system-range="168" aria-pressed="${(this._systemRange||24)===168}">7d</button><button data-system-range="720" aria-pressed="${(this._systemRange||24)===720}">30d</button></div>${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"modulation_output_kw",label:"Modulation output"},{key:"boiler_power_w",label:"Boiler electrical"}],"Boiler power and modulation","kW / W")}${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"water_supply_c",label:"Supply"},{key:"water_return_c",label:"Return"},{key:"indoor_average_c",label:"Indoor"},{key:"outdoor_c",label:"Outdoor"}],"Temperature behaviour","°C")}${this._systemTrendChart(attrs.system_history,this._systemRange||24,[{key:"active_flow_l_min",label:"Active configured flow"}],"Hydraulic flow","L/min")}${this._energyChart(attrs.energy_history,this._systemRange||720)}</div></div>
        <div class="section"><div class="section-title">Learning questions</div>
          <div class="subsection-title">People as human heat sources</div>
          <div class="subtle">Exploratory comparison of user-confirmed occupied and empty periods against Stage 6 coasting residuals. This is not yet a measured watts-per-person value and is not fed into the RC solver.</div>
          <div class="overview">
            <div class="metric"><span>Occupancy model</span><strong>${this._esc(attrs.occupancy_gain_learning?.status || "Collecting labelled periods")}</strong></div>
            <div class="metric"><span>Confirmed occupancy labels</span><strong>${attrs.occupancy_gain_learning?.labelled_occupancy_observations ?? 0}</strong></div>
            <div class="metric"><span>Rooms with comparison evidence</span><strong>${(attrs.occupancy_gain_learning?.rooms_with_comparison_evidence || []).length}</strong></div>
          </div>
          <div class="pumps">${Object.entries(attrs.occupancy_gain_learning?.rooms || {}).map(([id, item]) => {
            const room = rooms[id] || {};
            return `<article class="metric"><span>${this._esc(room.name || id)} · ${this._esc(item.status || "collecting")}</span><strong>Occupied ${item.occupied_comparison_count ?? 0} / empty ${item.unoccupied_comparison_count ?? 0} matched periods</strong><div class="subtle">Median residual: occupied ${this._fmt(item.median_occupied_residual_w, "W", 1)} · empty ${this._fmt(item.median_unoccupied_residual_w, "W", 1)}</div><div class="subtle">Occupancy-associated difference ${this._fmt(item.occupancy_associated_residual_difference_w, "W", 1)} · human W/person ${this._fmt(item.estimated_human_heat_w_per_person, "W/person", 1)}</div><div class="subtle">${this._esc(item.interpretation || "")}</div></article>`;
          }).join("") || '<p class="subtle">No room comparisons yet. Confirmed occupancy labels and matched Stage 6 coasting residuals are needed.</p>'}</div>
          <div class="subtle">These prompts label what happened during observed room events. They are contextual observations, not measured heat gains.</div>
          <div class="pumps">
            ${(attrs.learning_questions?.pending || []).map((question) => {
              const signalText = (question.signals || []).map(signal => `${this._esc(signal.kind.replaceAll("_"," "))} +${this._fmt(signal.delta, signal.unit, 1)}`).join(" · ");
              const choices = (question.answer_options || []).map(answer => {
                const labels = {occupied:"Someone was present",unoccupied:"Room was empty",unsure:"Not sure",shower:"Shower",cooking:"Cooking",laundry_or_cleaning:"Laundry / cleaning",other_moisture_source:"Other moisture source",none:"None",window_opened:"Window opened",door_opened:"Door opened",sensor_false_positive:"False sensor event"};
                return `<button type="button" class="learning-answer" data-learning-event="${this._esc(question.event_id)}" data-learning-answer="${this._esc(answer)}">${labels[answer] || this._esc(answer)}</button>`;
              }).join("");
              return `<article class="metric"><span>${this._esc(question.room_name)} · ${this._esc(new Date(question.timestamp).toLocaleString())}</span><strong>${this._esc(question.question)}</strong><div class="subtle">${signalText} · ${question.duration_minutes} min observation interval</div><div class="learning-answers">${choices}</div></article>`;
            }).join("") || '<p class="subtle">No unanswered event questions. New prompts appear when Recorder history contains a clear CO₂ or humidity rise.</p>'}
          </div>
          <div class="subtle">Answered labels remain stored as user-confirmed context and are not automatically converted into watts or RC parameters.</div>
        </div>
        <div class="section"><div class="section-title">Forecasts</div>
          <div class="subtle">Explainable short-term projections · confidence reflects sample coverage and trend consistency.</div>
          <div class="overview">
            <div class="metric"><span>Rooms with forecasts</span><strong>${attrs.predictions?.rooms_with_forecasts ?? 0} / ${entries.length}</strong></div>
            <div class="metric"><span>Average confidence ${this._info("Average confidence", this._metricHelp("Average confidence"))}</span><strong>${this._fmt(attrs.predictions?.average_confidence, "%", 0)}</strong></div>
            <div class="metric"><span>Projected gas today</span><strong>${this._fmt(attrs.predictions?.energy?.gas_kwh, "kWh", 1)}</strong></div>
            <div class="metric"><span>Projected electricity today</span><strong>${this._fmt(attrs.predictions?.energy?.electricity_kwh, "kWh", 1)}</strong></div>
          </div>
          <div class="pumps">
            ${entries.map((r) => {
              const p = attrs.predictions?.rooms?.[r.id] || {};
              return `<div class="metric"><span>${this._esc(r.name)} · ${p.status === "available" ? `confidence ${p.confidence}%` : "collecting data"}</span><strong>${p.status === "available" ? `1h ${this._fmt(p.temperature_1h)} · 3h ${this._fmt(p.temperature_3h)} · 6h ${this._fmt(p.temperature_6h)} · 12h ${this._fmt(p.temperature_12h)}` : "Forecast unavailable"}</strong><div class="subtle">${p.time_to_comfort_minutes != null ? `Time to comfort: ${this._duration(p.time_to_comfort_minutes * 60)} · ` : ""}${p.time_below_comfort_minutes != null ? `Below comfort in: ${this._duration(p.time_below_comfort_minutes * 60)} · ` : ""}${this._esc(p.note || "")}</div></div>`;
            }).join("")}
          </div>
          <div class="subtle">${this._esc(attrs.predictions?.energy?.note || "Energy forecast unavailable.")}</div>
        </div>
        <div class="section"><div class="section-title">Room details</div>
          ${entries.length ? `<select aria-label="Select room">${roomOptions}</select>${roomDetail}` : roomDetail}
        </div>
        <div class="section"><div class="section-title">Room heat-retention comparison</div>
          <div class="pumps">
            ${thermalRanking.length ? thermalRanking.map((r) => `<div class="metric"><span>${this._esc(r.name)}</span><strong>${this._fmt(r.heat_retention_hours_per_degree, "h/°C", 1)} · cooling ${this._fmt(r.cooling_rate_c_per_hour, "°C/h", 2)}</strong></div>`).join("") : '<p class="subtle">Waiting for enough closed-window cooling observations.</p>'}
          </div>
        </div>
        <div class="section"><div class="section-title">Advanced diagnostics</div>
          <div class="overview">
            ${entries.map((r) => `<div class="metric"><span>${this._esc(r.name)} · efficiency</span><strong>${r.score == null ? "Collecting data" : r.score + " / 100"}</strong><div class="subtle">${r.score_status === "available" ? Object.entries(r.score_components || {}).map(([k,v]) => `${this._esc(k.replaceAll("_"," "))}: ${v}`).join(" · ") : "At least two valid metrics and 12 temperature samples are required."}</div></div>`).join("")}
          </div>
          <div class="overview" style="margin-top:9px">
            ${Object.entries(attrs.advanced_diagnostics?.floor_area_analysis || {}).map(([floor, v]) => `<div class="metric"><span>${this._esc(floor.replaceAll("_"," "))} · configured area</span><strong>${this._fmt(v.configured_area_m2, "m²", 1)}</strong><div class="subtle">Area-weighted observed cooling: ${this._fmt(v.area_weighted_observed_cooling_c_per_hour, "°C/h", 2)} · ${v.rooms_with_area_and_cooling_data} rooms</div></div>`).join("")}
            <div class="metric"><span>Gas per degree day</span><strong>${this._fmt(attrs.advanced_diagnostics?.boiler_analysis?.gas_kwh_per_degree_day, "kWh/°C·d", 2)}</strong></div>
            <div class="metric"><span>Gas / electricity ratio</span><strong>${this._fmt(attrs.advanced_diagnostics?.boiler_analysis?.gas_to_electricity_ratio, "ratio", 2)}</strong></div>
            <div class="metric"><span>Historical days sampled</span><strong>${attrs.advanced_diagnostics?.diagnostic_data_days ?? 0}</strong></div>
          </div>
          <div class="subtle">${this._esc(attrs.advanced_diagnostics?.boiler_analysis?.note || "Boiler analysis unavailable.")}</div>
          <div class="insights" style="margin-top:9px">
            ${(attrs.advanced_diagnostics?.anomalies || []).length ? attrs.advanced_diagnostics.anomalies.map((item) => `<article class="insight ${item.severity === "warning" ? "insight-warning" : "insight-info"}"><div class="insight-top"><strong>${this._esc(item.title)}</strong><span class="severity">${this._esc(item.severity)}</span></div><p>${this._esc(item.detail)}</p></article>`).join("") : '<div class="empty-insights">No historical anomalies detected with the available baseline.</div>'}
          </div>
          <div class="subtle">Scores are comparative heuristics, not building energy ratings. Cooling rate is an observed °C/h indicator, not a physical heat-loss coefficient. Boiler combustion efficiency requires measured heat output.</div>
        </div>
      </ha-card>`;
    // Convert long analytical sections into compact, accessible disclosure panels.
    this.shadowRoot.querySelectorAll(".section").forEach((section) => {
      const heading = section.querySelector(".section-title");
      if (!heading) return;
      const disclosure = document.createElement("details");
      disclosure.className = "section";
      const summary = document.createElement("summary");
      summary.className = "section-title";
      summary.textContent = heading.textContent;
      const content = document.createElement("div");
      content.className = "section-content";
      [...section.children].forEach((child) => {
        if (child !== heading) content.appendChild(child);
      });
      disclosure.append(summary, content);
      section.replaceWith(disclosure);
      if (openSections.has(summary.textContent) || summary.textContent === "Forecasts" || summary.textContent === "Room details") disclosure.open = true;
    });
    const openEntity = (element) => {
      const entityId = element.dataset.entityId;
      if (!entityId || !this._hass?.states?.[entityId]) return;
      this.dispatchEvent(new CustomEvent("hass-more-info", {
        detail: { entityId }, bubbles: true, composed: true
      }));
    };
    this.shadowRoot.querySelectorAll(".entity-value").forEach(element => {
      element.addEventListener("click", () => openEntity(element));
      element.addEventListener("keydown", event => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openEntity(element);
        }
      });
    });
    this.shadowRoot.querySelectorAll(".info-button").forEach(button=>button.addEventListener("click",()=>{const existing=button.nextElementSibling;if(existing?.classList.contains("info-popover")){existing.remove();button.setAttribute("aria-expanded","false");this._openInfoKey=null;return;}this.shadowRoot.querySelectorAll(".info-popover").forEach(p=>p.remove());this.shadowRoot.querySelectorAll(".info-button").forEach(b=>b.setAttribute("aria-expanded","false"));const pop=document.createElement("div");pop.className="info-popover open";pop.textContent=button.dataset.info||"";button.insertAdjacentElement("afterend",pop);button.setAttribute("aria-expanded","true");this._openInfoKey=button.dataset.infoKey;}));
    if(this._openInfoKey){const button=[...this.shadowRoot.querySelectorAll(".info-button")].find(b=>b.dataset.infoKey===this._openInfoKey);if(button){const pop=document.createElement("div");pop.className="info-popover open";pop.textContent=button.dataset.info||"";button.insertAdjacentElement("afterend",pop);button.setAttribute("aria-expanded","true");}}
    const applyView=(view)=>{this._activeView=view;const card=this.shadowRoot.querySelector("ha-card");card?.classList.toggle("home-view",view==="home");this.shadowRoot.querySelectorAll(".tab").forEach(b=>{const active=b.dataset.view===view;b.setAttribute("aria-selected",String(active));b.setAttribute("tabindex",active?"0":"-1");});this.shadowRoot.querySelectorAll("details.section").forEach(s=>{const h=s.querySelector("summary")?.textContent||"";const tab=h==="Learning questions"?"learning":["Demand timeline","UFH circuit flow"].includes(h)?"demand":(h.startsWith("Heat flow")||h.startsWith("Power Sankey")||h.startsWith("Daily energy Sankey")||h.startsWith("Legacy hydraulic")||h.startsWith("Legacy daily hydraulic")||h.startsWith("Gas-reconciled")||h.startsWith("Heating season")||h.startsWith("Instant power")||h.startsWith("Daily energy")||h.startsWith("Weekly energy")||h.startsWith("Monthly energy")||h.startsWith("Heating-season energy")||h.startsWith("Seasonal energy")||h==="Envelope heat-flow balance"||h==="System trends")?"system":["Self-learning thermal model","Forecasts","Room details","Room heat-retention comparison","Advanced diagnostics"].includes(h)?"predict":"overview";s.hidden=tab!==view;});};
    this.shadowRoot.querySelectorAll(".tab").forEach(b=>b.addEventListener("click",()=>applyView(b.dataset.view)));applyView(this._activeView||"home");
    this.shadowRoot.querySelectorAll("[data-hours]").forEach(b=>b.addEventListener("click",()=>{this._demandHours=Number(b.dataset.hours);this._render();}));
    this.shadowRoot.querySelectorAll("[data-learning-event]").forEach(button=>button.addEventListener("click",async()=>{
      const entryId=attrs.entry_id;
      if(!entryId||!button.dataset.learningEvent||!button.dataset.learningAnswer)return;
      button.disabled=true;
      try{
        await this._hass.callService("heating_intelligence","answer_learning_question",{
          entry_id:entryId,event_id:button.dataset.learningEvent,answer:button.dataset.learningAnswer
        });
      }catch(error){console.error("Unable to save Heating Intelligence learning answer",error);button.disabled=false;}
    }));
    this.shadowRoot.querySelectorAll("[data-system-range]").forEach(b=>b.addEventListener("click",()=>{this._systemRange=Number(b.dataset.systemRange);this._render();}));
    const select = this.shadowRoot.querySelector("select");
    if (select) select.addEventListener("change", (event) => { this._selectedRoom = event.target.value; this._render(); });
    // _render() replaces the shadow DOM, so refresh the countdown text after
    // the new timer nodes exist instead of showing the markup's 25:00 default
    // until the next one-second ticker tick.
    this._updatePwmCountdownDisplay();
  }
  static getStubConfig() { return { entity:"sensor.heating_intelligence_overview", title:"Heating Intelligence" }; }
}
if (!customElements.get("heating-intelligence-card")) customElements.define("heating-intelligence-card", HeatingIntelligenceCard);
window.customCards = window.customCards || [];
window.customCards.push({ type:"heating-intelligence-card", name:"Heating Intelligence", description:"Heating, pump cycles and synchronisation with room details.", preview:true });
