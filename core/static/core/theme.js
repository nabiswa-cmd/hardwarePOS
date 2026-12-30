
/* =========================================================
   K8 SYSTEMS POS — FIXED LIGHT UI BEHAVIOUR
   Persistent light/dark theme, responsive tables and notifications
   ========================================================= */

(function () {
    "use strict";

    var root = document.documentElement;
    var themeKey = "pos-theme";
    var savedTheme = null;
    try { savedTheme = localStorage.getItem(themeKey); } catch (error) {}
    root.setAttribute("data-theme", savedTheme === "dark" ? "dark" : "light");

    var themeTransitionRunning = false;

    function applyTheme(theme, persist) {
        var value = theme === "dark" ? "dark" : "light";
        root.setAttribute("data-theme", value);
        if (document.body) document.body.setAttribute("data-theme", value);
        if (persist !== false) {
            try { localStorage.setItem(themeKey, value); } catch (error) {}
        }
        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            var isDark = value === "dark";
            var label = isDark ? "Switch to light mode" : "Switch to dark mode";
            button.checked = isDark;
            button.setAttribute("aria-label", label);
            button.setAttribute("title", label);
        });
    }

    function switchTheme(button) {
        if (themeTransitionRunning) return;
        var nextTheme = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
        var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        var switchLabel = button.closest(".k8-theme-switch");
        var rect = switchLabel ? switchLabel.getBoundingClientRect() : button.getBoundingClientRect();
        root.style.setProperty("--k8-theme-reveal-x", (rect.left + rect.width / 2) + "px");
        root.style.setProperty("--k8-theme-reveal-y", (rect.top + rect.height / 2) + "px");

        if (!reduceMotion && typeof document.startViewTransition === "function") {
            themeTransitionRunning = true;
            root.classList.add("k8-theme-reveal-active");
            try {
                var transition = document.startViewTransition(function () {
                    applyTheme(nextTheme);
                });
                function finishTransition() {
                    root.classList.remove("k8-theme-reveal-active");
                    root.style.removeProperty("--k8-theme-reveal-x");
                    root.style.removeProperty("--k8-theme-reveal-y");
                    themeTransitionRunning = false;
                }
                transition.finished.then(finishTransition, finishTransition);
                return;
            } catch (error) {
                root.classList.remove("k8-theme-reveal-active");
                themeTransitionRunning = false;
            }
        }

        applyTheme(nextTheme);
        root.style.removeProperty("--k8-theme-reveal-x");
        root.style.removeProperty("--k8-theme-reveal-y");
    }

    function initialiseThemeToggle() {
        applyTheme(root.getAttribute("data-theme"), false);
        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            if (button.dataset.themeInitialised === "true") return;
            button.dataset.themeInitialised = "true";
            button.addEventListener("click", function (event) {
                event.preventDefault();
                switchTheme(button);
            });
        });
    }

    /* ---------- Mobile responsive tables ---------- */

    function initialiseResponsiveTables() {
        if (!document.body.classList.contains("has-shell")) {
            return;
        }

        var tables = document.querySelectorAll("main table");

        tables.forEach(function (table) {
            /*
             * Do not automatically convert tables that explicitly
             * opt out using data-no-stack.
             */
            if (table.hasAttribute("data-no-stack")) {
                return;
            }

            if (table.dataset.responsiveInitialised === "true") {
                return;
            }

            var rows = Array.prototype.slice.call(
                table.querySelectorAll("tr")
            );

            var headerRow = rows.find(function (row) {
                return row.querySelector("th") &&
                    !row.querySelector("td");
            });

            if (!headerRow) {
                return;
            }

            var headers = Array.prototype.map.call(
                headerRow.children,
                function (cell) {
                    return cell.textContent.trim();
                }
            );

            table.classList.add("stack");
            headerRow.classList.add("hdr");

            rows.forEach(function (row) {
                if (row === headerRow) {
                    return;
                }

                Array.prototype.forEach.call(
                    row.children,
                    function (cell, index) {
                        if (
                            headers[index] &&
                            !cell.hasAttribute("colspan") &&
                            !cell.hasAttribute("data-label")
                        ) {
                            cell.setAttribute(
                                "data-label",
                                headers[index]
                            );
                        }
                    }
                );
            });

            table.dataset.responsiveInitialised = "true";
        });
    }

    /* ---------- Toast notifications ---------- */

    function initialiseToasts() {
        document.querySelectorAll(".toast").forEach(function (toast) {
            if (toast.dataset.toastInitialised === "true") {
                return;
            }

            toast.dataset.toastInitialised = "true";

            var dismissed = false;
            var timeout = null;

            function closeToast() {
                if (dismissed) {
                    return;
                }

                dismissed = true;

                if (timeout) {
                    clearTimeout(timeout);
                }

                toast.classList.add("out");

                window.setTimeout(function () {
                    if (toast.parentNode) {
                        toast.remove();
                    }
                }, 320);
            }

            toast.addEventListener("click", closeToast);

            timeout = window.setTimeout(
                closeToast,
                toast.classList.contains("error") ? 8000 : 4500
            );
        });
    }

    /* ---------- Initialise page ---------- */

    function initialise() {
        initialiseThemeToggle();
        initialiseResponsiveTables();
        initialiseToasts();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initialise);
    } else {
        initialise();
    }

})();
