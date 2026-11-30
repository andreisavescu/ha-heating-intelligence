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

console.log("Overview card payload reconstruction tests passed.");
