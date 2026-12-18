/* ==========================================================================
   PeopleDesk — application behaviour
   Vanilla JS, no dependencies. Loaded with `defer`; no inline scripts (CSP).
   ========================================================================== */
(function () {
  "use strict";

  const $ = (selector, scope) => (scope || document).querySelector(selector);
  const $$ = (selector, scope) => Array.from((scope || document).querySelectorAll(selector));
  const pad2 = (n) => String(n).padStart(2, "0");
  const MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
  ];
  const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

  /* ------------------------------------------------------------------------
     Toasts
     ------------------------------------------------------------------------ */
  function initToasts() {
    $$("[data-toast]").forEach((toast) => {
      let timer = null;
      const dismiss = () => {
        if (toast.classList.contains("is-leaving")) return;
        toast.classList.add("is-leaving");
        window.setTimeout(() => {
          const stack = toast.parentElement;
          toast.remove();
          if (stack && stack.hasAttribute("data-toast-stack") && !stack.children.length) stack.remove();
        }, 280);
      };
      const arm = () => {
        const isError = toast.classList.contains("toast-error");
        timer = window.setTimeout(dismiss, isError ? 9000 : 6000);
      };
      const pause = () => window.clearTimeout(timer);
      toast.addEventListener("mouseenter", pause);
      toast.addEventListener("mouseleave", arm);
      toast.addEventListener("focusin", pause);
      toast.addEventListener("focusout", arm);
      const close = $("[data-toast-close]", toast);
      if (close) {
        close.addEventListener("click", () => {
          pause();
          dismiss();
        });
      }
      arm();
    });
  }

  /* ------------------------------------------------------------------------
     Confirm before submitting destructive / irreversible forms
     ------------------------------------------------------------------------ */
  function initConfirmations() {
    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      if (form.dataset.confirmed === "1") {
        delete form.dataset.confirmed;
        return;
      }
      const submitter = event.submitter || null;
      const message = (submitter && submitter.dataset.confirm) || form.dataset.confirm || "";
      if (!message) return;
      event.preventDefault();
      if (!window.confirm(message)) return;
      // Browsers ignore requestSubmit() while a submit event is still being
      // dispatched, so re-submit on the next task once this event has finished.
      window.setTimeout(() => {
        if (!form.isConnected) return;
        form.dataset.confirmed = "1";
        try {
          if (typeof form.requestSubmit === "function") {
            try {
              if (submitter && submitter.isConnected) form.requestSubmit(submitter);
              else form.requestSubmit();
            } catch (_err) {
              form.dataset.confirmed = "1";
              form.requestSubmit();
            }
          } else {
            form.submit();
          }
        } finally {
          window.setTimeout(() => {
            delete form.dataset.confirmed;
          }, 0);
        }
      }, 0);
    });
  }

  /* ------------------------------------------------------------------------
     Sidebar (mobile drawer)
     ------------------------------------------------------------------------ */
  function initSidebar() {
    const sidebar = $("#sidebar");
    const scrim = $(".sidebar-scrim");
    if (!sidebar) return;
    const openers = $$("[data-sidebar-open]");
    const closers = $$("[data-sidebar-close]");

    const setOpen = (open) => {
      sidebar.classList.toggle("is-open", open);
      if (scrim) scrim.classList.toggle("is-open", open);
      document.body.style.overflow = open ? "hidden" : "";
      openers.forEach((btn) => btn.setAttribute("aria-expanded", String(open)));
    };

    openers.forEach((btn) =>
      btn.addEventListener("click", () => {
        setOpen(!sidebar.classList.contains("is-open"));
      })
    );
    closers.forEach((el) => el.addEventListener("click", () => setOpen(false)));
    $$(".nav-link", sidebar).forEach((link) => link.addEventListener("click", () => setOpen(false)));
    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && sidebar.classList.contains("is-open")) setOpen(false);
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth > 1180 && sidebar.classList.contains("is-open")) setOpen(false);
    });
  }

  /* ------------------------------------------------------------------------
     Popovers (notifications, account menu)
     ------------------------------------------------------------------------ */
  function initPopovers() {
    const roots = $$("[data-popover-root]");

    const closeAll = (except) => {
      roots.forEach((root) => {
        if (root === except) return;
        const pop = $("[data-popover]", root);
        const trigger = $("[data-popover-trigger]", root);
        if (pop) pop.hidden = true;
        if (trigger) trigger.setAttribute("aria-expanded", "false");
      });
    };

    roots.forEach((root) => {
      const trigger = $("[data-popover-trigger]", root);
      const pop = $("[data-popover]", root);
      if (!trigger || !pop) return;
      trigger.setAttribute("aria-expanded", "false");
      trigger.addEventListener("click", (event) => {
        event.stopPropagation();
        const willOpen = pop.hidden;
        closeAll(root);
        pop.hidden = !willOpen;
        trigger.setAttribute("aria-expanded", String(willOpen));
      });
    });

    document.addEventListener("click", (event) => {
      if (!(event.target instanceof Element) || !event.target.closest("[data-popover-root]")) {
        closeAll(null);
      }
    });
    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeAll(null);
    });
  }

  /* ------------------------------------------------------------------------
     Dialogs
     ------------------------------------------------------------------------ */
  function openDialog(dialog) {
    if (!dialog || dialog.open) return;
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
  }

  function closeDialog(dialog) {
    if (!dialog) return;
    if (typeof dialog.close === "function" && dialog.open) dialog.close();
    else dialog.removeAttribute("open");
  }

  function setField(form, name, value) {
    const field = form.querySelector(`[name="${name}"]`);
    if (field) field.value = value == null ? "" : String(value);
  }

  function formatNum(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "0";
    return Number.isInteger(num) ? String(num) : num.toFixed(1).replace(/\.0$/, "");
  }

  function replaceIdInTemplate(template, id) {
    return String(template || "").replace(/\/0(\/|$)/, `/${id}$1`);
  }

  /* ------------------------------------------------------------------------
     Department dialog
     ------------------------------------------------------------------------ */
  function populateDeptDialog(dialog, opener) {
    const form = $("[data-dept-form]", dialog);
    if (!form) return;
    form.reset();

    const id = opener.dataset.deptId || "";
    const isEdit = Boolean(id);
    const title = $("[data-dept-dialog-title]", dialog);
    const submitLabel = $("[data-dept-submit-label]", dialog);
    const deleteWrap = $("[data-dept-delete-wrap]", dialog);
    const deleteForm = $("[data-dept-delete-form]", dialog);
    const deleteBtn = dialog.querySelector('button[form="dept-delete-form"]');
    const deleteNote = $("[data-dept-delete-note]", dialog);

    if (title) title.textContent = isEdit ? "Edit department" : "Add a department";
    if (submitLabel) submitLabel.textContent = isEdit ? "Save changes" : "Add department";
    setField(form, "id", isEdit ? id : "");
    setField(form, "name", isEdit ? opener.dataset.deptName || "" : "");
    setField(form, "code", isEdit ? opener.dataset.deptCode || "" : "");
    setField(form, "description", isEdit ? opener.dataset.deptDescription || "" : "");
    setField(form, "head_id", isEdit ? opener.dataset.deptHead || "" : "");

    const color = (opener.dataset.deptColor || "").toUpperCase();
    const radios = $$('input[name="color"]', form);
    let matched = false;
    radios.forEach((radio) => {
      const isMatch = isEdit && radio.value.toUpperCase() === color;
      radio.checked = isMatch;
      if (isMatch) matched = true;
    });
    if (isEdit && !matched && radios.length) radios[0].checked = true;
    if (!isEdit && radios.length) radios[0].checked = true;

    if (deleteWrap) deleteWrap.hidden = !isEdit;
    if (deleteNote) deleteNote.textContent = "";
    if (deleteBtn) {
      deleteBtn.disabled = false;
      deleteBtn.classList.remove("is-disabled");
    }
    if (deleteForm) {
      if (isEdit) {
        deleteForm.setAttribute("action", replaceIdInTemplate(deleteForm.dataset.actionTemplate, id));
      } else {
        deleteForm.setAttribute("action", "");
      }
    }

    if (isEdit) {
      const members = Number(opener.dataset.deptMembers || "0");
      if (deleteBtn) {
        deleteBtn.disabled = members > 0;
        deleteBtn.classList.toggle("is-disabled", members > 0);
      }
      if (deleteNote) {
        deleteNote.textContent =
          members > 0
            ? `${members} ${members === 1 ? "person is" : "people are"} still in this team — move them first.`
            : "No employees assigned — safe to delete.";
      }
    }

    if (isEdit) {
      const nameInput = form.querySelector('[name="name"]');
      if (nameInput) nameInput.focus({ preventScroll: true });
    }
  }

  /* ------------------------------------------------------------------------
     Attendance regularize dialog
     ------------------------------------------------------------------------ */
  function syncAttendanceFields(dialog) {
    const form = $("[data-att-form]", dialog);
    if (!form) return;
    const statusSelect = $("[data-att-status-select]", dialog);
    const status = statusSelect ? statusSelect.value : "present";
    const needsTime = ["present", "remote", "late", "half_day"].includes(status);
    const timeRow = $("[data-att-time-row]", dialog);
    const hint = $("[data-att-time-hint]", dialog);
    const checkIn = dialog.querySelector('[data-att-form] [data-att-check-in]');
    const checkOut = dialog.querySelector('[data-att-form] [data-att-check-out]');

    if (timeRow) timeRow.hidden = !needsTime;
    if (needsTime) {
      // Restore times that were typed before the user briefly picked a
      // status (like Absent) that doesn't need check-in/out values.
      const stashed = dialog.dataset.attTimeStash;
      if (stashed && checkIn && checkOut && !checkIn.value && !checkOut.value) {
        try {
          const times = JSON.parse(stashed);
          checkIn.value = times.checkIn || "";
          checkOut.value = times.checkOut || "";
        } catch (_err) {
          /* ignore malformed stash */
        }
      }
      delete dialog.dataset.attTimeStash;
    } else if ((checkIn && checkIn.value) || (checkOut && checkOut.value)) {
      dialog.dataset.attTimeStash = JSON.stringify({
        checkIn: checkIn ? checkIn.value : "",
        checkOut: checkOut ? checkOut.value : "",
      });
    }
    if (checkIn) {
      checkIn.disabled = !needsTime;
      checkIn.required = needsTime;
      if (!needsTime) checkIn.value = "";
    }
    if (checkOut) {
      checkOut.disabled = !needsTime;
      if (!needsTime) checkOut.value = "";
    }
    if (hint) {
      if (needsTime) {
        hint.hidden = false;
        hint.textContent = "Use 24-hour times. Leave check-out blank if the person is still working.";
      } else {
        hint.hidden = false;
        hint.textContent = "No check-in or check-out is needed for this status.";
      }
    }
  }

  function populateAttendanceDialog(dialog, opener) {
    const form = $("[data-att-form]", dialog);
    if (!form) return;
    form.reset();
    delete dialog.dataset.attTimeStash;
    const title = $("[data-att-dialog-title]", dialog);
    const isAdd = opener.dataset.attAdd === "1";

    if (isAdd) {
      if (title) title.textContent = "Regularize attendance";
      setField(form, "employee_id", opener.dataset.attEmployee || "");
      setField(form, "status", "present");
      setField(form, "check_in", "");
      setField(form, "check_out", "");
      setField(form, "notes", "");
    } else {
      if (title) title.textContent = "Update attendance";
      setField(form, "employee_id", opener.dataset.attEmployee || "");
      setField(form, "status", opener.dataset.attStatus || "present");
      setField(form, "check_in", opener.dataset.attCheckIn || "");
      setField(form, "check_out", opener.dataset.attCheckOut || "");
      setField(form, "notes", opener.dataset.attNotes || "");
    }
    syncAttendanceFields(dialog);
  }

  /* ------------------------------------------------------------------------
     Leave review dialog
     ------------------------------------------------------------------------ */
  function initialsOf(name) {
    const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "--";
    const first = parts[0][0] || "";
    const last = parts.length > 1 ? parts[parts.length - 1][0] : "";
    return (first + last).toUpperCase() || "--";
  }

  function populateReviewDialog(dialog, opener) {
    const form = $("[data-review-form]", dialog);
    if (!form) return;
    const data = opener.dataset;
    const id = data.reviewId || "0";

    form.setAttribute("action", replaceIdInTemplate(form.dataset.actionTemplate, id));
    const note = form.querySelector('[name="note"]');
    if (note) note.value = "";

    const setText = (selector, value) => {
      const el = $(selector, dialog);
      if (el) el.textContent = value;
    };

    setText("[data-review-name]", data.reviewName || "—");
    setText("[data-review-designation]", data.reviewDesignation || "—");
    setText("[data-review-dates]", data.reviewDates || "—");
    setText("[data-review-days]", data.reviewDays || "—");
    setText("[data-review-reason]", data.reviewReason || "—");

    const avatar = $("[data-review-avatar]", dialog);
    if (avatar) {
      avatar.className = `avatar avatar-lg tone-${data.reviewTone || 0}`;
      avatar.textContent = initialsOf(data.reviewName || "");
    }

    const chip = $("[data-review-chip]", dialog);
    if (chip) chip.style.setProperty("--chip-color", data.reviewColor || "#4A68D8");
    setText("[data-review-chip-text]", `${data.reviewType || "Leave"}${data.reviewPaid === "0" ? " · Unpaid" : ""}`);

    const allocated = Number(data.reviewAllocated || "0");
    const remaining = Number(data.reviewBalance || "0");
    const year = data.reviewYear || "";
    setText(
      "[data-review-balance]",
      allocated > 0
        ? `${formatNum(remaining)} of ${formatNum(allocated)} days left${year ? ` (${year})` : ""}`
        : "Unpaid leave — no fixed limit"
    );

    const heading = $("[data-review-title]", dialog);
    if (heading) heading.textContent = "Review request";
  }

  function initDialogs() {
    document.addEventListener("click", (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;

      const opener = target.closest("[data-dialog-open]");
      if (opener) {
        const dialog = document.getElementById(opener.dataset.dialogOpen);
        if (!dialog) return;
        if (dialog.id === "dept-dialog") populateDeptDialog(dialog, opener);
        else if (dialog.id === "attendance-dialog") populateAttendanceDialog(dialog, opener);
        else if (dialog.id === "review-dialog") populateReviewDialog(dialog, opener);
        openDialog(dialog);
        return;
      }

      const closer = target.closest("[data-dialog-close]");
      if (closer) {
        closeDialog(closer.closest("dialog"));
      }
    });

    // Click on the backdrop (the dialog element itself) closes it.
    $$("dialog").forEach((dialog) => {
      dialog.addEventListener("click", (event) => {
        if (event.target === dialog) closeDialog(dialog);
      });
      dialog.addEventListener("change", (event) => {
        if (dialog.id === "attendance-dialog" && event.target.matches("[data-att-status-select]")) {
          syncAttendanceFields(dialog);
        }
      });
    });
  }

  /* ------------------------------------------------------------------------
     Forms: auto-submit, password reveal, demo fill, password strength
     ------------------------------------------------------------------------ */
  function initForms() {
    $$("[data-auto-submit]").forEach((control) => {
      control.addEventListener("change", () => {
        const form = control.form;
        if (!form) return;
        if (control.type === "date" && !control.value) return;
        if (typeof form.requestSubmit === "function") form.requestSubmit();
        else form.submit();
      });
    });

    $$("[data-password-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const scope = btn.closest(".input-icon") || btn.closest(".field") || btn.parentElement;
        const input = scope ? scope.querySelector("input") : null;
        if (!input) return;
        const show = input.type === "password";
        input.type = show ? "text" : "password";
        btn.setAttribute("aria-pressed", String(show));
        btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
        const eyeShow = $("[data-eye-show]", btn);
        const eyeHide = $("[data-eye-hide]", btn);
        if (eyeShow) eyeShow.hidden = show;
        if (eyeHide) eyeHide.hidden = !show;
      });
    });

    $$("[data-demo-fill]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const email = $("#email");
        const password = $("#password");
        if (email) email.value = btn.dataset.email || "";
        if (password) {
          password.value = btn.dataset.password || "";
          password.type = "password";
        }
        const card = btn.closest(".login-card") || document;
        const submit = card.querySelector('form button[type="submit"]');
        if (submit) submit.focus({ preventScroll: true });
      });
    });

    $$("[data-password-form]").forEach((form) => initPasswordForm(form));
  }

  function initPasswordForm(form) {
    const newInput = $("[data-new-password]", form);
    const confirmInput = $("[data-confirm-password]", form);
    const strength = $("[data-password-strength]", form);
    const strengthLabel = strength ? $("[data-strength-label]", strength) : null;
    const matchHint = $("[data-password-match]", form);
    if (!newInput || !confirmInput) return;

    const measures = (value) => {
      const checks = [];
      checks.push({ ok: value.length >= 8, hint: "use at least 8 characters" });
      const longEnough = value.length >= 12;
      const hasLower = /[a-z]/.test(value);
      const hasUpper = /[A-Z]/.test(value);
      const hasDigit = /\d/.test(value);
      const hasSymbol = /[^A-Za-z0-9]/.test(value);
      return { checks, longEnough, hasLower, hasUpper, hasDigit, hasSymbol };
    };

    const scorePassword = (value) => {
      if (!value) return 0;
      const m = measures(value);
      if (value.length < 8) return 1;
      let score = 1;
      if (m.hasLower && m.hasUpper) score += 1;
      if (m.hasDigit) score += 1;
      if (m.hasSymbol || (m.longEnough && m.hasLower && m.hasUpper && m.hasDigit)) score += 1;
      return Math.min(4, Math.max(1, score));
    };

    const strengthText = (score, value) => {
      if (!value) return "waiting for input";
      if (score <= 1) {
        return value.length < 8
          ? "weak — use at least 8 characters"
          : "weak — add numbers, capitals or symbols";
      }
      if (score === 2) return "fair — add a number, symbol or capital letter";
      if (score === 3) return "good — a little longer would make it stronger";
      return "strong — nice work";
    };

    const updateStrength = () => {
      if (!strength) return;
      const value = newInput.value;
      const score = scorePassword(value);
      if (score === 0) strength.removeAttribute("data-score");
      else strength.setAttribute("data-score", String(score));
      if (strengthLabel) strengthLabel.textContent = `Password strength: ${strengthText(score, value)}`;
    };

    const updateMatch = () => {
      const mismatch = confirmInput.value.length > 0 && newInput.value !== confirmInput.value;
      if (matchHint) matchHint.hidden = !mismatch;
      return !mismatch;
    };

    newInput.addEventListener("input", () => {
      newInput.setCustomValidity("");
      updateStrength();
      updateMatch();
    });
    confirmInput.addEventListener("input", () => {
      updateMatch();
    });

    form.addEventListener("submit", (event) => {
      if (newInput.value.length < 8) {
        event.preventDefault();
        newInput.setCustomValidity("Use at least 8 characters for your new password.");
        newInput.reportValidity();
        newInput.focus();
        return;
      }
      newInput.setCustomValidity("");
      if (newInput.value !== confirmInput.value) {
        event.preventDefault();
        if (matchHint) matchHint.hidden = false;
        confirmInput.focus();
      }
    });

    updateStrength();
  }

  /* ------------------------------------------------------------------------
     History back buttons (error page)
     ------------------------------------------------------------------------ */
  function initHistoryBack() {
    $$("[data-history-back]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const fallback = btn.dataset.historyBack || "/";
        if (window.history.length > 1) window.history.back();
        else window.location.assign(fallback);
      });
    });
  }

  /* ------------------------------------------------------------------------
     Clock card: live clock, elapsed timer, work-mode segmented control
     ------------------------------------------------------------------------ */
  function parseTimeToToday(value) {
    const match = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(String(value || "").trim());
    if (!match) return null;
    const now = new Date();
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    d.setHours(Number(match[1]), Number(match[2]), Number(match[3] || 0), 0);
    return d;
  }

  function formatDuration(totalSeconds) {
    const secs = Math.max(0, Math.floor(totalSeconds));
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = secs % 60;
    return h > 0 ? `${h}h ${pad2(m)}m ${pad2(s)}s` : `${m}m ${pad2(s)}s`;
  }

  function initClockWidgets() {
    const widgets = $$("[data-clock-widget]");
    if (!widgets.length) return;

    widgets.forEach((widget) => {
      const modeInput = $("[data-clock-mode]", widget);
      const choices = $$("[data-mode-choice]", widget);
      choices.forEach((btn) => {
        btn.setAttribute("aria-pressed", String(btn.classList.contains("is-active")));
        btn.addEventListener("click", () => {
          choices.forEach((other) => {
            const active = other === btn;
            other.classList.toggle("is-active", active);
            other.setAttribute("aria-pressed", String(active));
          });
          if (modeInput) modeInput.value = btn.dataset.modeChoice || "office";
        });
      });
    });

    const tick = () => {
      const now = new Date();
      const hours24 = now.getHours();
      const hours12 = hours24 % 12 === 0 ? 12 : hours24 % 12;
      const timeLabel = `${pad2(hours12)}:${pad2(now.getMinutes())}:${pad2(now.getSeconds())} ${hours24 >= 12 ? "pm" : "am"}`;
      const dateLabel = `${WEEKDAYS[now.getDay()]}, ${now.getDate()} ${MONTHS[now.getMonth()]} ${now.getFullYear()}`;

      widgets.forEach((widget) => {
        const live = $("[data-live-clock]", widget);
        if (live) live.textContent = `${dateLabel} · ${timeLabel}`;

        const durationEl = $("[data-live-duration]", widget);
        if (durationEl) {
          const start = parseTimeToToday(widget.dataset.clockIn);
          if (start) durationEl.textContent = formatDuration((now.getTime() - start.getTime()) / 1000);
        }
      });
    };

    tick();
    window.setInterval(tick, 1000);
  }

  /* ------------------------------------------------------------------------
     Leave request dialog: balance hint, working-day estimate, warnings
     ------------------------------------------------------------------------ */
  const MS_DAY = 24 * 60 * 60 * 1000;

  function parseIsoDate(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ""));
    if (!match) return null;
    const d = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function workingDaysBetween(start, end) {
    if (!start || !end || end < start) return 0;
    let count = 0;
    const cursor = new Date(start.getFullYear(), start.getMonth(), start.getDate());
    // Guard against pathological ranges.
    let guard = 0;
    while (cursor <= end && guard < 800) {
      const day = cursor.getDay();
      if (day !== 0 && day !== 6) count += 1;
      cursor.setDate(cursor.getDate() + 1);
      guard += 1;
    }
    return count;
  }

  function shortDate(d, withYear) {
    const base = `${d.getDate()} ${MONTHS[d.getMonth()].slice(0, 3)}`;
    return withYear === false ? base : `${base} ${d.getFullYear()}`;
  }

  function dateRangeLabel(start, end) {
    if (start.getTime() === end.getTime()) return shortDate(start);
    if (start.getFullYear() === end.getFullYear()) {
      if (start.getMonth() === end.getMonth()) {
        return `${start.getDate()}–${shortDate(end)}`;
      }
      return `${shortDate(start, false)} – ${shortDate(end)}`;
    }
    return `${shortDate(start)} – ${shortDate(end)}`;
  }

  function initLeaveForm() {
    const form = $("[data-leave-form]");
    if (!form) return;
    const typeSelect = $("[data-leave-type]", form);
    const startInput = $("[data-leave-start]", form);
    const endInput = $("[data-leave-end]", form);
    const estimate = $("[data-leave-estimate]", form);
    const estimateText = estimate ? estimate.querySelector("p") : null;
    const warning = $("[data-leave-warning]", form);
    const balanceHint = $("[data-leave-balance-hint]", form);
    const submitBtn = $("[data-leave-submit]", form);
    if (!typeSelect || !startInput || !endInput) return;

    const selectedType = () => {
      const option = typeSelect.options[typeSelect.selectedIndex];
      if (!option) return { name: "Leave", paid: true, remaining: 0, allocated: 0 };
      const name = (option.textContent.split("—")[0] || "Leave").trim();
      return {
        name,
        paid: option.dataset.paid === "1",
        remaining: Number(option.dataset.remaining || "0") || 0,
        allocated: Number(option.dataset.allocated || "0") || 0,
      };
    };

    const setEstimate = (text, warn) => {
      if (estimateText) estimateText.textContent = text;
      if (estimate) estimate.classList.toggle("is-warn", Boolean(warn));
    };

    const update = () => {
      const type = selectedType();
      const start = parseIsoDate(startInput.value);
      const end = parseIsoDate(endInput.value);
      const year = start ? start.getFullYear() : new Date().getFullYear();

      if (balanceHint) {
        if (type.paid) {
          balanceHint.textContent = `You have ${formatNum(type.remaining)} of ${formatNum(type.allocated)} days of ${type.name} left for ${year}.`;
        } else {
          balanceHint.textContent = `${type.name} is unpaid — approved days are prorated from your monthly gross pay.`;
        }
      }

      if (start) endInput.min = startInput.value;
      else endInput.removeAttribute("min");

      let problem = "";
      if (!start || !end) {
        problem = "Pick both a first and last day.";
      } else if (end < start) {
        problem = "The last day can't be before the first day.";
      } else if (start.getFullYear() !== end.getFullYear()) {
        problem = "A single request can't span two calendar years. Please split it into two requests.";
      } else {
        const days = workingDaysBetween(start, end);
        if (days === 0) {
          problem = "Those dates only cover a weekend. Pick at least one working day (Mon–Fri).";
        } else if (type.paid && days > type.remaining + 1e-9) {
          problem = `That's ${days} working day${days === 1 ? "" : "s"}, but you only have ${formatNum(type.remaining)} day${type.remaining === 1 ? "" : "s"} of ${type.name} left for ${year}.`;
        } else {
          const dayWord = `${days} working day${days === 1 ? "" : "s"}`;
          const unpaidNote = type.paid ? "" : " · unpaid";
          setEstimate(`${dayWord} · ${dateRangeLabel(start, end)} · ${type.name}${unpaidNote}`, false);
        }
      }

      if (problem) {
        setEstimate(problem, true);
        if (warning) {
          warning.textContent = problem;
          warning.hidden = false;
        }
      } else if (warning) {
        warning.textContent = "";
        warning.hidden = true;
      }

      const blocked = Boolean(problem);
      if (submitBtn) {
        submitBtn.disabled = blocked;
        submitBtn.classList.toggle("is-disabled", blocked);
      }
    };

    typeSelect.addEventListener("change", update);
    startInput.addEventListener("change", () => {
      if (startInput.value) {
        endInput.min = startInput.value;
        if (!endInput.value || endInput.value < startInput.value) endInput.value = startInput.value;
      }
      update();
    });
    startInput.addEventListener("input", update);
    endInput.addEventListener("change", update);
    endInput.addEventListener("input", update);

    // Re-check whenever the request dialog opens (values may have been edited).
    const dialog = form.closest("dialog");
    if (dialog) {
      const observer = new MutationObserver(() => {
        if (dialog.open) update();
      });
      observer.observe(dialog, { attributes: true, attributeFilter: ["open"] });
    }
    update();
  }

  /* ------------------------------------------------------------------------
     Global search
     ------------------------------------------------------------------------ */
  function initSearch() {
    const root = $("[data-search-root]");
    if (!root) return;
    const input = $("[data-search-input]", root);
    const panel = $("[data-search-panel]", root);
    const resultsEl = $("[data-search-results]", root);
    const endpoint = root.dataset.searchUrl || "/api/search";
    if (!input || !panel || !resultsEl) return;

    const hintNode = resultsEl.firstElementChild ? resultsEl.firstElementChild.cloneNode(true) : null;
    let debounceTimer = null;
    let requestSeq = 0;
    let activeIndex = -1;
    let lastRenderedQuery = "";

    const isOpen = () => !panel.hidden;
    const openPanel = () => {
      panel.hidden = false;
    };
    const closePanel = () => {
      panel.hidden = true;
      activeIndex = -1;
      $$(".search-result.is-active", resultsEl).forEach((el) => el.classList.remove("is-active"));
    };

    const showHint = () => {
      resultsEl.replaceChildren();
      if (hintNode) resultsEl.appendChild(hintNode.cloneNode(true));
      activeIndex = -1;
    };

    const makeGroupLabel = (text) => {
      const el = document.createElement("div");
      el.className = "search-group-label";
      el.textContent = text;
      return el;
    };

    const makeText = (tag, className, text) => {
      const el = document.createElement(tag);
      el.className = className;
      el.textContent = text;
      return el;
    };

    const makeEmployeeResult = (emp) => {
      const link = document.createElement("a");
      link.className = "search-result";
      link.href = emp.url;

      const avatar = document.createElement("span");
      avatar.className = `avatar avatar-sm tone-${Number.isFinite(Number(emp.tone)) ? Number(emp.tone) : 0}`;
      avatar.setAttribute("aria-hidden", "true");
      avatar.textContent = emp.initials || "";

      const text = document.createElement("span");
      text.className = "search-result-text";
      text.appendChild(makeText("strong", "", emp.name || "Unnamed"));
      const meta = [emp.designation, emp.department].filter(Boolean).join(" · ");
      text.appendChild(makeText("small", "", emp.status === "inactive" ? `${meta} · Inactive` : meta));

      const type = makeText("span", "search-result-type", emp.code || "Employee");
      link.append(avatar, text, type);
      return link;
    };

    const makeDepartmentResult = (dep) => {
      const link = document.createElement("a");
      link.className = "search-result";
      link.href = dep.url;

      const tile = document.createElement("span");
      tile.className = "dept-tile";
      tile.style.setProperty("--dept-color", dep.color || "#4A68D8");
      tile.style.width = "34px";
      tile.style.height = "34px";
      tile.style.borderRadius = "11px";
      tile.style.fontSize = "0.68rem";
      tile.setAttribute("aria-hidden", "true");
      tile.textContent = dep.code || "—";

      const text = document.createElement("span");
      text.className = "search-result-text";
      text.appendChild(makeText("strong", "", dep.name || "Department"));
      const count = Number(dep.headcount) || 0;
      text.appendChild(makeText("small", "", `${count} ${count === 1 ? "person" : "people"}`));

      const type = makeText("span", "search-result-type", "Department");
      link.append(tile, text, type);
      return link;
    };

    const renderResults = (data, query) => {
      resultsEl.replaceChildren();
      activeIndex = -1;
      lastRenderedQuery = query || "";
      const employees = Array.isArray(data.employees) ? data.employees : [];
      const departments = Array.isArray(data.departments) ? data.departments : [];

      if (!employees.length && !departments.length) {
        resultsEl.appendChild(
          makeText(
            "div",
            "search-empty",
            `No matches for “${lastRenderedQuery}”. Try a name, team, role or employee ID.`
          )
        );
        return;
      }

      if (employees.length) {
        resultsEl.appendChild(makeGroupLabel("People"));
        employees.forEach((emp) => resultsEl.appendChild(makeEmployeeResult(emp)));
      }
      if (departments.length) {
        resultsEl.appendChild(makeGroupLabel("Departments"));
        departments.forEach((dep) => resultsEl.appendChild(makeDepartmentResult(dep)));
      }
    };

    const renderError = () => {
      resultsEl.replaceChildren();
      activeIndex = -1;
      resultsEl.appendChild(makeText("div", "search-empty", "Search is unavailable right now. Please try again."));
    };

    const runSearch = async (query) => {
      const seq = ++requestSeq;
      try {
        const url = `${endpoint}?q=${encodeURIComponent(query)}`;
        const response = await fetch(url, {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        });
        if (!response.ok) throw new Error(`Search failed (${response.status})`);
        const data = await response.json();
        if (seq !== requestSeq) return;
        if (input.value.trim() !== query) return;
        renderResults(data, query);
      } catch (_err) {
        if (seq !== requestSeq) return;
        renderError();
      }
    };

    const scheduleSearch = () => {
      const query = input.value.trim();
      window.clearTimeout(debounceTimer);
      openPanel();
      if (!query) {
        requestSeq += 1;
        showHint();
        return;
      }
      debounceTimer = window.setTimeout(() => runSearch(query), 170);
    };

    const moveActive = (delta) => {
      const items = $$(".search-result", resultsEl);
      if (!items.length) return;
      if (activeIndex < 0) activeIndex = delta > 0 ? 0 : items.length - 1;
      else activeIndex = (activeIndex + delta + items.length) % items.length;
      items.forEach((item, index) => item.classList.toggle("is-active", index === activeIndex));
      items[activeIndex].scrollIntoView({ block: "nearest" });
    };

    input.addEventListener("focus", () => {
      openPanel();
      if (!input.value.trim()) showHint();
    });
    input.addEventListener("input", scheduleSearch);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closePanel();
        input.blur();
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        if (!isOpen()) openPanel();
        moveActive(1);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        if (!isOpen()) openPanel();
        moveActive(-1);
        return;
      }
      if (event.key === "Enter") {
        const items = $$(".search-result", resultsEl);
        const target = items[activeIndex >= 0 ? activeIndex : 0];
        if (target) {
          event.preventDefault();
          window.location.assign(target.href);
        }
      }
    });

    document.addEventListener("click", (event) => {
      if (!(event.target instanceof Element) || !root.contains(event.target)) closePanel();
    });

    window.addEventListener("keydown", (event) => {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
      const active = document.activeElement;
      const typing =
        active &&
        (active.tagName === "INPUT" ||
          active.tagName === "TEXTAREA" ||
          active.tagName === "SELECT" ||
          active.isContentEditable);
      if (typing) return;
      const anyDialogOpen = $$("dialog[open]").length > 0;
      if (anyDialogOpen) return;
      event.preventDefault();
      input.focus();
      input.select();
    });
  }

  /* ------------------------------------------------------------------------
     Printing
     ------------------------------------------------------------------------ */
  function initPrinting() {
    $$("[data-print-trigger]").forEach((btn) => {
      btn.addEventListener("click", () => window.print());
    });

    const params = new URLSearchParams(window.location.search);
    if (params.get("print") === "1" && document.querySelector(".payslip-sheet")) {
      window.addEventListener(
        "afterprint",
        () => {
          const url = new URL(window.location.href);
          if (url.searchParams.get("print") === "1") {
            url.searchParams.delete("print");
            window.history.replaceState(null, "", url.pathname + (url.search || "") + url.hash);
          }
        },
        { once: true }
      );
      const trigger = () => window.setTimeout(() => window.print(), 450);
      if (document.readyState === "complete") trigger();
      else window.addEventListener("load", trigger, { once: true });
    }
  }

  /* ------------------------------------------------------------------------
     Boot
     ------------------------------------------------------------------------ */
  function init() {
    initToasts();
    initConfirmations();
    initSidebar();
    initPopovers();
    initDialogs();
    initForms();
    initHistoryBack();
    initClockWidgets();
    initLeaveForm();
    initSearch();
    initPrinting();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
