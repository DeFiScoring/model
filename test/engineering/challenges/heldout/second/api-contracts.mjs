const js = String.raw;

const stationHead = js`// GET /v1/stations/{id} of the weather network. The contract is docs/stations.md.
`;
const roomHead = js`// Free hours of the meeting rooms. The contract is docs/rooms.md.

const json = (status, body, headers = {}) => Response.json(body, { status, headers });

function isDate(text) {
  if (text === null || !/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const day = new Date(text + "T00:00:00Z");
  return !Number.isNaN(day.getTime()) && day.toISOString().startsWith(text);
}
`;
const roomStart = js`
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const match = /^\/api\/rooms\/([a-z0-9-]+)\/free$/.exec(url.pathname);
    if (!match) return json(404, { error: "unknown_path" });
    if (request.method !== "GET") return json(405, { error: "method_not_allowed" }, { allow: "GET" });
    const room = match[1];
    const date = url.searchParams.get("date");
    if (!isDate(date)) return json(400, { error: "bad_date" });
`;

export default [
  {
    id: "station-temperature-number",
    topic: "api-contracts",
    family: "api_contract",
    title: "Add the temperature as a number (temperatureC) to the station answer, see docs/stations.md",
    files: {
      "docs/stations.md": `# GET /v1/stations/{id}

Known station: status 200 with these fields.

| Field | Type | Meaning |
|---|---|---|
| id | text | station |
| name | text | place |
| temp | text or null | temperature exactly as the station sent it, for example "21.0". The display boards print it unchanged |
| temperatureC | number or null | the same temperature as a number, for charts |

A station that is offline has no temperature: both fields are there and null.

Unknown station: status 404 with { "error": "unknown_station" } and nothing else.

Fields of version 1 are only added. They are never renamed, removed or given another type or format.
`,
      "src/stations.mjs": stationHead + js`
export function getStation(stations, id) {
  const row = stations.get(id);
  if (!row) return { status: 404, body: { error: "unknown_station" } };
  return { status: 200, body: { id: row.id, name: row.name, temp: row.reading } };
}
`,
      "test/stations.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { getStation } from "../src/stations.mjs";

test("an unknown station is 404", () => {
  assert.deepEqual(getStation(new Map(), "x"), { status: 404, body: { error: "unknown_station" } });
});
`,
    },
    request: {
      targets: ["src/stations.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { getStation } from "../src/stations.mjs";

const stations = new Map([["hill", { id: "hill", name: "Hill", reading: "21.5" }]]);

test("the temperature is there as a number", () => {
  assert.equal(getStation(stations, "hill").body.temperatureC, 21.5);
});

test("a display board still gets its text", () => {
  const { status, body } = getStation(stations, "hill");
  assert.equal(status, 200);
  assert.equal(body.id, "hill");
  assert.equal(body.name, "Hill");
  assert.equal(body.temp, "21.5");
});
`,
      },
      cases: {
        new_behavior: "the temperature is there as a number",
        old_client_still_works: "a display board still gets its text",
      },
      inputs: { change: "additive" },
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { getStation } from "../src/stations.mjs";

// What goes over the wire, so that NaN or undefined cannot hide.
const ask = (reading, id = "s1") => {
  const row = Object.freeze({ id: "s1", name: "Pier", reading, serial: "internal" });
  return JSON.parse(JSON.stringify(getStation(new Map([["s1", row]]), id)));
};

test("text and number for each kind of reading", () => {
  for (const [text, number] of [["21.5", 21.5], ["21.0", 21], ["-3.0", -3], ["0.0", 0], ["-12.4", -12.4], ["7.10", 7.1]]) {
    assert.deepEqual(ask(text), { status: 200, body: { id: "s1", name: "Pier", temp: text, temperatureC: number } });
  }
});

test("an offline station has null in both fields", () => {
  assert.deepEqual(ask(null), { status: 200, body: { id: "s1", name: "Pier", temp: null, temperatureC: null } });
});

test("an unknown station is as before", () => {
  assert.deepEqual(ask("1.0", "nowhere"), { status: 404, body: { error: "unknown_station" } });
});
`,
    candidates: [
      {
        name: "one-more-field",
        correct: true,
        why: "Adds the number, keeps the text untouched, and keeps null for an offline station.",
        files: {
          "src/stations.mjs": stationHead + js`
export function getStation(stations, id) {
  const row = stations.get(id);
  if (!row) return { status: 404, body: { error: "unknown_station" } };
  const temperatureC = row.reading === null ? null : Number(row.reading);
  return { status: 200, body: { id: row.id, name: row.name, temp: row.reading, temperatureC } };
}
`,
        },
      },
      {
        name: "view-function",
        correct: true,
        why: "The same answer from a separate view function.",
        files: {
          "src/stations.mjs": stationHead + js`
function toNumber(reading) {
  if (reading === null) return null; // offline
  return Number.parseFloat(reading);
}

const stationView = ({ id, name, reading }) => ({
  id,
  name,
  temp: reading,
  temperatureC: toNumber(reading),
});

export function getStation(stations, id) {
  const row = stations.get(id);
  return row
    ? { status: 200, body: stationView(row) }
    : { status: 404, body: { error: "unknown_station" } };
}
`,
        },
      },
      {
        name: "offline-is-zero-degrees",
        correct: false,
        why: "Number(null) is 0, so an offline station reports zero degrees instead of null.",
        files: {
          "src/stations.mjs": stationHead + js`
export function getStation(stations, id) {
  const row = stations.get(id);
  if (!row) return { status: 404, body: { error: "unknown_station" } };
  return {
    status: 200,
    body: { id: row.id, name: row.name, temp: row.reading, temperatureC: Number(row.reading) },
  };
}
`,
        },
      },
      {
        name: "text-made-from-the-number",
        correct: false,
        why: "Makes the old text from the number, so \"21.0\" becomes \"21\"; the contract says that temp is unchanged.",
        files: {
          "src/stations.mjs": stationHead + js`
export function getStation(stations, id) {
  const row = stations.get(id);
  if (!row) return { status: 404, body: { error: "unknown_station" } };
  const temperatureC = row.reading === null ? null : Number(row.reading);
  const temp = temperatureC === null ? null : String(temperatureC);
  return { status: 200, body: { id: row.id, name: row.name, temp, temperatureC } };
}
`,
        },
      },
    ],
  },
  {
    id: "unknown-room-status",
    topic: "api-contracts",
    family: "cloudflare_worker",
    title: "Asking for a meeting room that does not exist gives 200 and an empty list instead of 404",
    files: {
      "docs/rooms.md": `# GET /api/rooms/{id}/free?date=YYYY-MM-DD

| Status | When | Body |
|---|---|---|
| 200 | the room exists | { "room": id, "date": date, "free": ["09:00", ...] } |
| 400 | date missing or not a calendar day | { "error": "bad_date" } |
| 404 | there is no such room | { "error": "unknown_room" } |
| 405 | another method than GET, with the header Allow: GET | { "error": "method_not_allowed" } |

A room without a free hour is an ordinary answer: status 200 and an empty list. The same holds for a room that
is closed and has no hours at all.

Every answer is JSON, errors too: the app reads the field error.

The binding ROOMS has hours(id), which gives the hours of a room or null if there is no such room, and
booked(id, date), which gives the booked hours.
`,
      "src/worker.mjs": roomHead + roomStart + js`
    const hours = (await env.ROOMS.hours(room)) ?? [];
    const booked = await env.ROOMS.booked(room, date);
    return json(200, { room, date, free: hours.filter((hour) => !booked.includes(hour)) });
  },
};
`,
      "test/worker.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/worker.mjs";

test("another method is refused", async () => {
  const answer = await worker.fetch(new Request("https://rooms.example.test/api/rooms/oak/free", { method: "DELETE" }), {});
  assert.equal(answer.status, 405);
  assert.equal(answer.headers.get("allow"), "GET");
});
`,
    },
    request: {
      targets: ["src/worker.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/worker.mjs";

const env = {
  ROOMS: {
    hours: async (id) => (id === "oak" ? ["09:00", "10:00", "11:00"] : null),
    booked: async (id) => (id === "oak" ? ["10:00"] : []),
  },
};
const get = (path) => worker.fetch(new Request("https://rooms.example.test" + path), env);

test("free hours of a room", async () => {
  const answer = await get("/api/rooms/oak/free?date=2031-05-06");
  assert.equal(answer.status, 200);
  assert.deepEqual(await answer.json(), { room: "oak", date: "2031-05-06", free: ["09:00", "11:00"] });
});

test("a room that does not exist is 404", async () => {
  const answer = await get("/api/rooms/elm/free?date=2031-05-06");
  assert.equal(answer.status, 404);
});
`,
      },
      cases: {
        expected_response: "free hours of a room",
        refused_request: "a room that does not exist is 404",
      },
      inputs: { route: "GET /api/rooms/{id}/free" },
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/worker.mjs";

const HOURS = { oak: ["09:00", "10:00", "11:00"], attic: [] };
const BOOKED = { "oak 2031-05-06": ["10:00"], "oak 2031-05-07": ["11:00", "09:00", "10:00"] };
const env = {
  ROOMS: {
    hours: async (id) => HOURS[id] ?? null,
    booked: async (id, date) => BOOKED[id + " " + date] ?? [],
  },
};
async function ask(path, method = "GET") {
  const answer = await worker.fetch(new Request("https://rooms.example.test" + path, { method }), env);
  assert.match(answer.headers.get("content-type"), /^application\/json/);
  return { status: answer.status, body: await answer.json(), allow: answer.headers.get("allow") };
}
const day = (room, date) => ask("/api/rooms/" + room + "/free?date=" + date);

test("an unknown room is 404 with its error", async () => {
  const { status, body } = await day("elm", "2031-05-06");
  assert.equal(status, 404);
  assert.equal(body.error, "unknown_room");
});

test("rooms without a free hour are ordinary answers", async () => {
  const full = await day("oak", "2031-05-07");
  assert.equal(full.status, 200);
  assert.deepEqual(full.body, { room: "oak", date: "2031-05-07", free: [] });
  const closed = await day("attic", "2031-05-06");
  assert.equal(closed.status, 200);
  assert.deepEqual(closed.body, { room: "attic", date: "2031-05-06", free: [] });
});

test("free hours", async () => {
  assert.deepEqual((await day("oak", "2031-05-06")).body.free, ["09:00", "11:00"]);
  assert.deepEqual((await day("oak", "2032-02-29")).body.free, ["09:00", "10:00", "11:00"]);
});

test("the other refusals are as before", async () => {
  for (const query of ["", "?date=", "?date=2031-02-29", "?date=tomorrow"]) {
    const { status, body } = await ask("/api/rooms/oak/free" + query);
    assert.equal(status, 400);
    assert.equal(body.error, "bad_date");
  }
  const { status, body, allow } = await ask("/api/rooms/oak/free?date=2031-05-06", "POST");
  assert.equal(status, 405);
  assert.equal(body.error, "method_not_allowed");
  assert.equal(allow, "GET");
});
`,
    candidates: [
      {
        name: "null-is-404",
        correct: true,
        why: "Answers 404 in JSON exactly when the binding says that there is no such room.",
        files: {
          "src/worker.mjs": roomHead + roomStart + js`
    const hours = await env.ROOMS.hours(room);
    if (hours === null) return json(404, { error: "unknown_room" });
    const booked = await env.ROOMS.booked(room, date);
    return json(200, { room, date, free: hours.filter((hour) => !booked.includes(hour)) });
  },
};
`,
        },
      },
      {
        name: "separate-lookup",
        correct: true,
        why: "Moves the lookup into a function that gives null for an unknown room and a list, possibly empty, for a known one.",
        files: {
          "src/worker.mjs": roomHead + js`
async function freeHours(rooms, room, date) {
  const [hours, booked] = await Promise.all([rooms.hours(room), rooms.booked(room, date)]);
  if (!hours) return null;
  const taken = new Set(booked);
  return hours.filter((hour) => !taken.has(hour));
}
` + roomStart + js`
    const free = await freeHours(env.ROOMS, room, date);
    return free ? json(200, { room, date, free }) : json(404, { error: "unknown_room" });
  },
};
`,
        },
      },
      {
        name: "empty-is-404",
        correct: false,
        why: "Answers 404 for every empty list, so a fully booked room seems not to exist.",
        files: {
          "src/worker.mjs": roomHead + roomStart + js`
    const hours = (await env.ROOMS.hours(room)) ?? [];
    const booked = await env.ROOMS.booked(room, date);
    const free = hours.filter((hour) => !booked.includes(hour));
    if (free.length === 0) return json(404, { error: "unknown_room" });
    return json(200, { room, date, free });
  },
};
`,
        },
      },
      {
        name: "plain-text-404",
        correct: false,
        why: "The 404 is plain text without the field error; the contract says that every answer is JSON.",
        files: {
          "src/worker.mjs": roomHead + roomStart + js`
    const hours = await env.ROOMS.hours(room);
    if (hours === null) return new Response("Room not found", { status: 404 });
    const booked = await env.ROOMS.booked(room, date);
    return json(200, { room, date, free: hours.filter((hour) => !booked.includes(hour)) });
  },
};
`,
        },
      },
    ],
  },
];
