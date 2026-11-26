"""Pair takes with returns. Same algorithm as pairEvents() in static/app.js -
keep them in sync (tests/pairing_cases.json is checked against both).

Input: one day's non-deleted events (dicts with id, action, vehicle_number,
event_time, created_at, return_of).
Rules, events sorted by (event_time, created_at, id):
  1. A return with return_of closes exactly that take (if it exists and is
     not already closed by an earlier return_of).
  2. Remaining returns with a number close the open take with that number.
  3. A take for a number that is already open makes the earlier take
     'no_return' (superseded) and opens the new one.
  4. A return that closes nothing is 'no_take'.
Output: list of rentals {take, ret, status} with status in
  'ok' | 'open' | 'no_return' | 'no_take', in chronological order.
'open' = take with no return yet that is not superseded (= out now).
"""


def _key(e):
    return (e.get("event_time") or "", e.get("created_at") or "", e.get("id") or "")


def pair_events(events):
    evs = sorted((e for e in events if not e.get("deleted_at")), key=_key)
    takes = {e["id"]: e for e in evs if e["action"] == "take"}
    rental_of_take = {}  # take id -> rental dict
    rentals = []

    def num(e):
        n = e.get("vehicle_number")
        n = str(n).strip() if n is not None else ""
        return n or None

    # pass 1: explicit return_of links
    claimed = set()
    linked_returns = set()
    for e in evs:
        if e["action"] == "return" and e.get("return_of"):
            t = takes.get(e["return_of"])
            if t is not None and t["id"] not in claimed:
                claimed.add(t["id"])
                linked_returns.add(e["id"])
                r = {"take": t, "ret": e, "status": "ok"}
                rental_of_take[t["id"]] = r

    # pass 2: chronological, by number
    open_by_num = {}
    for e in evs:
        if e["action"] == "take":
            if e["id"] in claimed:
                rentals.append(rental_of_take[e["id"]])
                continue
            r = {"take": e, "ret": None, "status": "open"}
            rentals.append(r)
            n = num(e)
            if n is not None:
                prev = open_by_num.get(n)
                if prev is not None:
                    prev["status"] = "no_return"
                open_by_num[n] = r
        else:
            if e["id"] in linked_returns:
                continue
            n = num(e)
            r = open_by_num.pop(n, None) if n is not None else None
            if r is not None:
                r["ret"] = e
                r["status"] = "ok"
            else:
                rentals.append({"take": None, "ret": e, "status": "no_take"})
    return rentals


def open_takes(events):
    return [r["take"] for r in pair_events(events) if r["status"] == "open"]


def is_take_closed(events, take_id):
    for r in pair_events(events):
        if r["take"] is not None and r["take"]["id"] == take_id:
            return r["ret"] if r["status"] == "ok" else None
    return None
