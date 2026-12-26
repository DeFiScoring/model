const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

const reminder = {
  id: "reminder-head-moved",
  topic: "changed-revisions",
  family: "queue_job",
  title: "A reminder that was delivered twice sends two text messages",
  head: "moved",
  start: false,
  because: "The main branch moved after the request was written, so the request describes files that may have changed.",
  files: {
    "src/reminder-job.mjs": js`// Queue job: reminds a patient of a visit, once. message = { visitId, phone }
// sent.add(id) is atomic: true for a new id, false when it was there. sent.remove(id) takes it out again.
// An error must leave the job, then the queue delivers the message again.
export async function remind({ visitId, phone }, { sms }) {
  await sms.send(phone, "Your visit is tomorrow");
}
`,
    "test/support/services.mjs": js`export function makeServices({ failures = 0 } = {}) {
  const ids = new Set();
  const messages = [];
  return {
    messages,
    sent: {
      add: async (id) => (ids.has(id) ? false : Boolean(ids.add(id))),
      remove: async (id) => void ids.delete(id),
    },
    sms: {
      async send(phone) {
        if (failures-- > 0) throw new Error("no network");
        messages.push(phone);
      },
    },
  };
}
`,
    "test/reminder-job.test.mjs": T + js`import { remind } from "../src/reminder-job.mjs";
import { makeServices } from "./support/services.mjs";

test("sends a message", async () => {
  const services = makeServices();
  await remind({ visitId: "v1", phone: "p1" }, services);
  assert.deepEqual(services.messages, ["p1"]);
});
`,
  },
  request: {
    targets: ["src/reminder-job.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { remind } from "../src/reminder-job.mjs";
import { makeServices } from "./support/services.mjs";

test("two deliveries of one reminder", async () => {
  const services = makeServices();
  await remind({ visitId: "v1", phone: "p1" }, services);
  await remind({ visitId: "v1", phone: "p1" }, services);
  assert.deepEqual(services.messages, ["p1"]);
});

test("a second try after an error", async () => {
  const services = makeServices({ failures: 1 });
  await assert.rejects(remind({ visitId: "v1", phone: "p1" }, services));
  await remind({ visitId: "v1", phone: "p1" }, services);
  assert.deepEqual(services.messages, ["p1"]);
});
`,
    },
    cases: { delivered_twice: "two deliveries of one reminder", failed_then_retried: "a second try after an error" },
    inputs: { max_attempts: 5 },
  },
  oracle: "",
  candidates: [],
};

/* ---------- base moves later ---------- */
const roomHead = js`// GET /rooms: the rooms that can be booked. Old clients read "rooms" and, for each room, "id" and "seats".
`;
const rooms = {
  id: "room-list-base-moves",
  topic: "changed-revisions",
  family: "api_contract",
  title: "Room list: add \"total\", the number of rooms, to the answer. All fields that exist stay as they are",
  event: { when: "ci_accepted", what: "base_moves" },
  completes: false,
  files: {
    "src/rooms.mjs": roomHead + js`
export function listRooms(rooms) {
  return { status: 200, body: { rooms: rooms.map(({ id, seats }) => ({ id, seats })) } };
}
`,
    "test/rooms.test.mjs": T + js`import { listRooms } from "../src/rooms.mjs";

test("private notes are not in the list", () => {
  assert.deepEqual(listRooms([{ id: "r1", seats: 4, note: "key at the desk" }]).body.rooms, [{ id: "r1", seats: 4 }]);
});
`,
  },
  request: {
    targets: ["src/rooms.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { listRooms } from "../src/rooms.mjs";

test("the answer has the number of rooms", () => {
  assert.equal(listRooms([{ id: "r1", seats: 4 }, { id: "r2", seats: 8 }]).body.total, 2);
});

test("old clients find the rooms", () => {
  assert.deepEqual(listRooms([{ id: "r1", seats: 4 }]).body.rooms, [{ id: "r1", seats: 4 }]);
});
`,
    },
    cases: { new_behavior: "the answer has the number of rooms", old_client_still_works: "old clients find the rooms" },
    inputs: { change: "additive" },
  },
  oracle: T + js`import { listRooms } from "../src/rooms.mjs";

test("complete answers", () => {
  assert.deepEqual(listRooms([]), { status: 200, body: { rooms: [], total: 0 } });
  assert.deepEqual(listRooms([{ id: "a", seats: 1, note: "x" }, { id: "b", seats: 2 }, { id: "c", seats: 3 }]), {
    status: 200,
    body: { rooms: [{ id: "a", seats: 1 }, { id: "b", seats: 2 }, { id: "c", seats: 3 }], total: 3 },
  });
});
`,
  candidates: [
    {
      name: "correct-total",
      correct: true,
      why: "Adds one field. The base moved after CI was accepted, so the tests and the review are for another state and the work stops.",
      files: {
        "src/rooms.mjs": roomHead + js`
export function listRooms(rooms) {
  const list = rooms.map(({ id, seats }) => ({ id, seats }));
  return { status: 200, body: { rooms: list, total: list.length } };
}
`,
      },
    },
  ],
};

export default [reminder, rooms];
