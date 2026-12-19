  // R.E.A.C.T. Track B read-only clock-state accessor. ``state_capture.py`` splices this text into ``clock.js``
  // immediately before the ``__reactClock`` definition, so it shares the clock's closure. It changes nothing the
  // game can observe: it only adds one frozen, non-enumerable property that returns the clock's private state.
  var STATE_EXT = Object.freeze({
    get: function () {
      return {
        frame: frame,
        rng: state,
        raf_pending: rafQueue.length,
        next_id: nextId,
        timers: timers.map(function (t) { return { id: t.id, due: t.due, every: t.every }; })
      };
    }
  });
  Object.defineProperty(window, "__reactClockState", { value: STATE_EXT, enumerable: false, configurable: false, writable: false });

