(function() {
    "use strict";

    var STORAGE_KEY = "a11yPrefs";
    var root = document.documentElement;

    var defaults = {
        grayscale: false,
        invert: false,
        saturate: false,
        links: false,
        fontSize: 100, // %
        lineHeight: 15 // *0.1 -> 1.5
    };

    var state = Object.assign({}, defaults, loadPrefs());

    var fab = document.getElementById("a11y-fab");
    var dock = document.getElementById("a11y-dock");
    if (!fab || !dock) return;
    var closeBtn = document.getElementById("a11y-close");
    var resetBtn = document.getElementById("a11y-reset");
    var fontInput = document.getElementById("a11y-fontsize");
    var lineInput = document.getElementById("a11y-lineheight");
    var toggleButtons = dock.querySelectorAll("[data-toggle]");

    function loadPrefs() {
        try {
            var raw = localStorage.getItem(STORAGE_KEY);
            return raw ? JSON.parse(raw) : {};
        } catch (e) {
            return {};
        }
    }

    function savePrefs() {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
        } catch (e) {
            /* almacenamiento no disponible: los ajustes no persisten entre páginas */
        }
    }

    // ---- filtros visuales combinados y modo oscuro real ----
    function applyFilters() {
        root.style.filter = "";
        root.classList.toggle("a11y-grayscale", !!state.grayscale);
        root.classList.toggle("a11y-saturate", !!state.saturate);

        var isDark = !!state.invert;
        root.classList.toggle("dark-mode", isDark);
        root.setAttribute("data-theme", isDark ? "dark" : "light");
        if (document.body) {
            document.body.classList.toggle("dark-mode", isDark);
            document.body.classList.toggle("light-mode", !isDark);
        }
    }

    function applyLinks() {
        root.classList.toggle("a11y-links", state.links);
    }

    function applyFontSize() {
        var scale = state.fontSize / 100;
        root.style.fontSize = state.fontSize === 100 ? "" : state.fontSize + "%";
        root.style.setProperty("--a11y-font-scale", scale.toFixed(2));
        root.classList.toggle("a11y-font-scaled", state.fontSize !== 100);
    }

    function applyLineHeight() {
        var value = (state.lineHeight / 10).toFixed(1);
        root.style.lineHeight = "";
        root.style.setProperty("--a11y-line-height", value);
        root.classList.toggle("a11y-line-scaled", state.lineHeight !== 15);
    }

    function syncControls() {
        toggleButtons.forEach(function(btn) {
            var key = btn.dataset.toggle;
            btn.setAttribute("aria-checked", String(!!state[key]));
        });
        fontInput.value = state.fontSize;
        document.querySelector('output[for="a11y-fontsize"]').textContent = state.fontSize + "%";
        lineInput.value = state.lineHeight;
        document.querySelector('output[for="a11y-lineheight"]').textContent = (state.lineHeight / 10).toFixed(1);
    }

    function applyAll() {
        applyFilters();
        applyLinks();
        applyFontSize();
        applyLineHeight();
        syncControls();
    }

    // ---- interacciones ----
    toggleButtons.forEach(function(btn) {
        btn.addEventListener("click", function() {
            var key = btn.dataset.toggle;
            state[key] = !state[key];
            applyAll();
            savePrefs();
        });
    });

    fontInput.addEventListener("input", function() {
        state.fontSize = Number(fontInput.value);
        applyAll();
        savePrefs();
    });

    lineInput.addEventListener("input", function() {
        state.lineHeight = Number(lineInput.value);
        applyAll();
        savePrefs();
    });

    resetBtn.addEventListener("click", function() {
        state = Object.assign({}, defaults);
        applyAll();
        savePrefs();
    });

    function openDock() {
        dock.hidden = false;
        fab.setAttribute("aria-expanded", "true");
        var firstControl = dock.querySelector(".a11y-item, button, input");
        if (firstControl && typeof firstControl.focus === "function") {
            try {
                firstControl.focus({ preventScroll: true });
            } catch (e) {
                firstControl.focus();
            }
        }
    }

    function closeDock(returnFocus) {
        dock.hidden = true;
        fab.setAttribute("aria-expanded", "false");
        if (returnFocus && typeof fab.focus === "function") {
            try {
                fab.focus({ preventScroll: true });
            } catch (e) {
                fab.focus();
            }
        }
    }

    fab.addEventListener("click", function() {
        dock.hidden ? openDock() : closeDock(false);
    });
    if (closeBtn) {
        closeBtn.addEventListener("click", function() {
            closeDock(true);
        });
    }

    document.addEventListener("keydown", function(e) {
        if (e.key === "Escape" && !dock.hidden) closeDock(true);
    });
    document.addEventListener("click", function(e) {
        if (!dock.hidden && !dock.contains(e.target) && e.target !== fab && !fab.contains(e.target)) {
            closeDock(false);
        }
    });

    window.addEventListener("storage", function(e) {
        if (e.key === STORAGE_KEY) {
            state = Object.assign({}, defaults, loadPrefs());
            applyAll();
        }
    });

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", applyFilters);
    }

    // ---- estado inicial (persistente entre páginas) ----
    applyAll();
})();