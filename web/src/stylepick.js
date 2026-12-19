// The owner's style-option controller, shared by the page's theme (AOTY-65/76) and background
// (AOTY-96) pickers (AOTY-128). It holds only what the two have identically: whose page it is (the
// target, {kind, id}), the stored value, the owner's pick waiting to save, the save timer, and the
// per-viewer remembered value. Each kind keeps its own "page shown" and "cleared" rules in app.js,
// because those differ (a background's stored value is unknown until a chart or status says; a theme
// falls back to the default), and passes its side effects in as callbacks.
// No DOM here. A classic script: it sets globalThis.aotyStylePick before app.js runs.
(function (root) {
  "use strict";

  const same = (a, b) => !!a && !!b && a.kind === b.kind && a.id === b.id;

  // spec:
  //   fallback          the value meaning "nothing stored" (a theme's default, a background's "none")
  //   storageKey(t)     the remembered value's localStorage key for target t
  //   savePath(t), body(id)  the api route and JSON body a save posts
  //   apiCall(method, path, body) -> {status, body}
  //   saveMs            how long after a pick it saves (a newer pick in between replaces it); a
//                     number, or a function read at each pick
  //   onRollback(saved) a failed save: show the stored value again
  //   onSaved(id)       a save landed (after `saved` is set)
  //   say(text, opts)   the status rail; track(id) the analytics event; onSignedOut()
  //   errors {word: text}, failText, savedText  the rail's words
  //   storage, setTimeout, clearTimeout  injectable for tests
  function createStylePicker(spec) {
    const storage = () => (spec.storage !== undefined ? spec.storage : root.localStorage);
    const setT = spec.setTimeout || ((f, ms) => root.setTimeout(f, ms));
    const clearT = spec.clearTimeout || (t => root.clearTimeout(t));
    let target = null, saved = null, picked = null, timer = 0;

    function remember(t, id) {
      try {
        if (id === spec.fallback || id == null) storage().removeItem(spec.storageKey(t));
        else storage().setItem(spec.storageKey(t), id);
      } catch (_) { /* blocked storage: fine, there's just no head start */ }
    }

    function recall(t) {
      try { return storage().getItem(spec.storageKey(t)); } catch (_) { return null; }
    }

    async function save(id) {
      const t = target;
      if (!t || id !== picked) return "stale";
      const r = await spec.apiCall("POST", spec.savePath(t), spec.body(id));
      // The page or the pick moved on. A rename keeps the page (same kind, new slug), so a group
      // matches on kind alone: the target is the renamed one, which the value moved with.
      const moved = !target || target.kind !== t.kind || (t.kind === "user" && target.id !== t.id);
      if (moved || id !== picked) return "stale";
      if (r.status === 200) {
        // The pick stays the page's for this session: a chart.json fetched before the restyle lands
        // still names the old value, so later statuses are ignored while `picked` is set.
        saved = id;
        remember(target, id);
        spec.say(spec.savedText, {fade: true});
        spec.track(id);
        if (spec.onSaved) spec.onSaved(id);
        return "saved";
      }
      picked = null;
      spec.onRollback(saved);
      const word = r.body && typeof r.body.error === "string" ? r.body.error : "";
      spec.say((Object.hasOwn(spec.errors, word) && spec.errors[word]) || spec.failText);
      if (word === "signed_out") spec.onSignedOut();
      return "failed";
    }

    return {
      get target() { return target; },
      get saved() { return saved; },
      get picked() { return picked; },

      // A page's target; a different one forgets the pick. Returns whether it changed.
      setTarget(t) {
        const changed = !same(target, t);
        if (changed) picked = null;
        target = t;
        return changed;
      },
      setSaved(id) { saved = id; },
      remember,
      recall,

      // The status API (a user) or GET api/groups/<id> (a group) carries the stored value too.
      // Returns the value to show, or null when it changes nothing: no page, a pick waiting to save
      // (the pick wins until its save lands), or the same value.
      fromStatus(id) {
        if (!target || picked) return null;
        if (id === saved) return null;
        saved = id;
        remember(target, id);
        return id;
      },

      // The owner picked: the caller shows it at once; it saves saveMs later. The target is read
      // when the timer fires, not now: a group renamed in between has moved its slug.
      pick(id) {
        picked = id;
        spec.say("");
        clearT(timer);
        // saveMs may be a function, read now: app.js creates the background's picker above the
        // const it names (a temporal dead zone otherwise).
        timer = setT(() => save(id), typeof spec.saveMs === "function" ? spec.saveMs() : spec.saveMs);
      },
      save,

      // The group moved to a new slug (a rename): the remembered value moves with it, and a pick
      // not saved yet is kept (it saves to the new slug).
      followRename(newId) {
        if (!target || target.kind !== "group") return;
        remember(target, spec.fallback);
        target = {kind: "group", id: newId};
        if (saved != null) remember(target, saved);
      },

      // Off a page: forget whose it was. savedTo is the kind's resting value.
      reset(savedTo = null) {
        clearT(timer);
        target = picked = null;
        saved = savedTo;
      },
    };
  }

  const api = {createStylePicker};
  root.aotyStylePick = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
