const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

global.HTMLElement = class HTMLElement {};
global.customElements = { get: () => undefined, define: () => undefined };
global.window = { customCards: [] };
const source = fs.readFileSync(
  "custom_components/heating_intelligence/www/heating-intelligence-card.js",
  "utf8"
);
vm.runInThisContext(source + "\n;globalThis.__HeatingIntelligenceCard = HeatingIntelligenceCard;");

const Card = globalThis.__HeatingIntelligenceCard;
const card = new Card();
card._config = { entity: "sensor.heating_intelligence_overview" };

function makePayload(targetLength) {
  const rooms = Object.fromEntries(
    Array.from({ length: 9 }, (_, index) => [
      `room_${index + 1}`,
      { name: `Room ${index + 1}`, floor: index < 5 ? "ground_floor" : "upstairs" }
    ])
  );
  const payload = { rooms, regression_marker: "overview-room-history", padding: "" };
  const baseLength = JSON.stringify(payload).length;
  assert.ok(baseLength <= targetLength, "fixture base payload must fit target size");
  payload.padding = "x".repeat(targetLength - baseLength);
  const serialized = JSON.stringify(payload);
  assert.equal(serialized.length, targetLength);
  return { payload, serialized };
}

function makeStates(serialized, { omitPart = null } = {}) {
  const states = {
    "sensor.heating_intelligence_overview": {
      state: "0",
      attributes: {
        overview_payload_format: "json_chunks",
        overview_payload_part_count: 107,
        overview_payload_characters: 959558,
        room_count: 9,
        legacy_marker: "fallback"
      }
    }
  };
  for (let index = 1; index <= 128; index += 1) {
    const start = (index - 1) * 9000;
    const chunk = index <= 107 ? serialized.slice(start, start + 9000) : "";
    if (index === omitPart) continue;
    states[`sensor.heating_intelligence_audits_overview_payload_part_${index}`] = {
      state: chunk ? "populated" : "empty",
      attributes: { payload_json_chunk: chunk, part: index, part_count: 107 }
    };
  }
  return states;
}

// Exact shape reported by the user's HA instance: 107 populated chunks,
// 21 pre-created empty slots, and a 959,558-character JSON payload.
{
  const { payload, serialized } = makePayload(959558);
  const card = new Card();
  card._config = { entity: "sensor.heating_intelligence_overview" };
  card._hass = { states: makeStates(serialized) };
  const reconstructed = card._overviewAttributes(card._hass.states[card._config.entity]);
  assert.equal(Object.keys(reconstructed.rooms).length, 9);
  assert.deepEqual(Object.keys(reconstructed.rooms), Object.keys(payload.rooms));
  assert.equal(reconstructed.regression_marker, "overview-room-history");
  assert.equal(reconstructed.padding.length, payload.padding.length);
}

// A missing chunk must not silently return a partial or malformed payload;
// the legacy compact attributes remain the safe fallback.
{
  const { serialized } = makePayload(959558);
  const card = new Card();
  card._config = { entity: "sensor.heating_intelligence_overview" };
  card._hass = { states: makeStates(serialized, { omitPart: 50 }) };
  const master = card._hass.states[card._config.entity];
  const result = card._overviewAttributes(master);
  assert.equal(result.legacy_marker, "fallback");
  assert.equal(result.rooms, undefined);
}



// Physical Model view reads compact diagnostic entities directly and remains
// independent of the large overview payload.
{
  const card = new Card();
  card._hass = { states: {
    "sensor.physical_model_summary": {
      state: "0",
      attributes: {
        overall_interpretation: "physical_priors_learning_incomplete",
        building: { configured_room_count: 9, known_envelope_surface_count: 36, envelope_status: "configured" },
        thermal_capacity: {
          room_results: 1, rooms_with_exploratory_capacity: 1, rooms_with_validated_capacity: 0,
          rooms: { living: { status: "exploratory", effective_room_capacity: 4200 } }
        },
        ufh_slab: { room_nodes: 1, floor_nodes: 2, transfer_identification_status: "not_identified" },
        multizone_identification: { status: "insufficient_history", rooms_with_eligible_intervals: 0, rooms_with_holdout_results: 0 },
        gain_learning: { status: "collecting", rooms_with_sufficient_evidence: [], room_results: 0 },
        measurements: { configured_global_source_count: 8, rooms_with_temperature: 9, rooms_with_humidity: 7, rooms_with_co2: 2, water_side_measurement: { available: false, status: "missing_measured_flow" } },
        next_steps: ["Add measured water flow before calibrating heat delivery."]
      }
    },
    "sensor.stage_3_thermal_capacity": {
      state: "1",
      attributes: { rooms: { living: { status: "exploratory", effective_room_capacity: 4200 } } }
    },
    "sensor.stage_5_ufh_slab_model": {
      state: "2",
      attributes: { rooms: { living: { combined_screed_and_finish_capacity_wh_per_k: 1800 } } }
    },
    "sensor.stage_6_gain_model": {
      state: "0",
      attributes: { rooms: { living: { status: "insufficient_evidence" } } }
    }
  }};
  card._entityStateByName = name => {
    const target = name.toLowerCase().replaceAll(" ", "_");
    return Object.entries(card._hass.states).find(([id]) => id.endsWith(target))?.[1] || null;
  };
  const html = card._physicalModelPanel();
  assert.match(html, /9 \/ 36/);
  assert.match(html, /4200 Wh\/K/);
  assert.match(html, /1800 Wh\/K/);
  assert.match(html, /missing measured flow|missing_measured_flow/);
  assert.match(html, /Add measured water flow/);
  assert.match(html, /Exploratory estimates are not validated measurements/);
}
{
  const card = new Card();
  card._hass = { states: {} };
  card._entityStateByName = () => null;
  assert.match(card._physicalModelPanel(), /Physical Model Summary is not available yet/);
}


{
  const card = new Card();
  const rooms = {
    kitchen: { name: "Kitchen", floor: "ground_floor" },
    living: { name: "Living", floor: "ground_floor" },
    hall: { name: "Hall", floor: "upstairs" }
  };
  const html = card._heatFlowSankey({ circuits: {
    shared: {
      flow_active: true,
      active_configured_flow_l_min: 2,
      estimated_thermal_power_w: 1000,
      demand_floor: "ground_floor",
      served_rooms: ["living", "hall"],
      segments: [
        { room_id: "living", length_m: 80, heat_transfer: true },
        { room_id: "hall", length_m: 20, heat_transfer: true },
        { room_id: "kitchen", length_m: 5, heat_transfer: false }
      ]
    }
  }}, rooms, "modulation");
  assert.match(html, /Living<\/text><text[^>]*>800 W/);
  assert.match(html, /Hall<\/text><text[^>]*>200 W/);
  assert.doesNotMatch(html, /Living<\/text><text[^>]*>500 W/);
  assert.match(html, /1\.00 kW/);
}

{
  const card = new Card();
  const rooms = {
    living: { name: "Living", floor: "ground_floor" },
    hall: { name: "Hall", floor: "upstairs" }
  };
  const html = card._heatFlowSankey({ circuits: {
    shared: {
      flow_active: true,
      active_configured_flow_l_min: 2,
      estimated_thermal_power_w: 1000,
      demand_floor: "ground_floor",
      served_rooms: ["living", "hall"],
      segments: []
    }
  }}, rooms, "modulation");
  assert.match(html, /No room allocations are available/);
  assert.match(html, /withheld rather than split equally/);
}

console.log("Overview card payload reconstruction tests passed.");
