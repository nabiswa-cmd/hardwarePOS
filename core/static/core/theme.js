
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

    function applyTheme(theme) {
        var value = theme === "dark" ? "dark" : "light";
        root.setAttribute("data-theme", value);
        if (document.body) document.body.setAttribute("data-theme", value);
        try { localStorage.setItem(themeKey, value); } catch (error) {}
        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            var isDark = value === "dark";
            var label = isDark ? "Switch to light mode" : "Switch to dark mode";
            button.setAttribute("aria-label", label);
            button.setAttribute("title", label);
            button.setAttribute("aria-pressed", String(isDark));
        });
    }

    function initialiseThemeToggle() {
        applyTheme(root.getAttribute("data-theme"));
        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            if (button.dataset.themeInitialised === "true") return;
            button.dataset.themeInitialised = "true";
            button.addEventListener("click", function () {
                applyTheme(root.getAttribute("data-theme") === "dark" ? "light" : "dark");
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
