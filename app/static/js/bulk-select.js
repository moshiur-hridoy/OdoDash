/*
 * Row selection for bulk actions (templates/bulk/_select.html).
 *
 * [data-bulk] wraps one list. The script only tracks what is ticked and shows
 * the action bar; the form posts the ticked ids, or all_matching=1 for every
 * record the current filters match.
 */
(function () {
    'use strict';
    var root = document.querySelector('[data-bulk]');
    var bar = root && root.querySelector('[data-bulk-bar]');
    if (!bar) return;

    var items = Array.prototype.slice.call(root.querySelectorAll('[data-bulk-item]'));
    var pageBox = root.querySelector('[data-bulk-page]');
    var everything = bar.querySelector('input[name="all_matching"]');
    var count = bar.querySelector('[data-bulk-count]');
    var banner = root.querySelector('[data-bulk-banner]');
    var starters = document.querySelectorAll('[data-bulk-start]');
    var total = Number(bar.getAttribute('data-total'));
    var selecting = false;

    function sync() {
        var ticked = items.filter(function (box) { return box.checked; }).length;
        var all = everything.value === '1';
        var shown = all ? total : ticked;
        items.forEach(function (box) {
            box.closest('tr').classList.toggle('is-selected', box.checked);
        });
        if (pageBox) {
            pageBox.checked = ticked > 0 && ticked === items.length;
            pageBox.indeterminate = ticked > 0 && ticked < items.length;
        }
        count.textContent = count.getAttribute('data-template').replace('{n}', shown);
        bar.querySelectorAll('[data-bulk-action]').forEach(function (button) {
            button.disabled = !shown;
        });
        bar.hidden = !shown && !selecting;
        if (banner) {
            banner.hidden = !(ticked === items.length && total > items.length);
            banner.querySelector('[data-bulk-offer]').hidden = all;
            banner.querySelector('[data-bulk-everything-on]').hidden = !all;
        }
    }

    function tickPage(on) {
        everything.value = '0';
        items.forEach(function (box) { box.checked = on; });
        sync();
    }

    function setSelecting(on) {
        selecting = on;
        root.classList.toggle('is-selecting', on);
        document.body.classList.toggle('bulk-selecting', on);
    }

    root.addEventListener('change', function (event) {
        if (event.target === pageBox) return tickPage(pageBox.checked);
        if (!event.target.hasAttribute('data-bulk-item')) return;
        everything.value = '0';
        sync();
    });

    root.addEventListener('click', function (event) {
        if (event.target.closest('[data-bulk-everything]')) {
            everything.value = '1';
            return sync();
        }
        if (event.target.closest('[data-bulk-select-page]')) return tickPage(true);
        if (event.target.closest('[data-bulk-clear]')) {
            setSelecting(false);
            return tickPage(false);
        }
        // In phone select mode the whole row is the target.
        var row = selecting && event.target.closest('tbody tr');
        if (!row || event.target.closest('a, button, input, label')) return;
        var box = row.querySelector('[data-bulk-item]');
        if (!box) return;
        box.checked = !box.checked;
        everything.value = '0';
        sync();
    });

    starters.forEach(function (button) {
        button.addEventListener('click', function () {
            setSelecting(true);
            sync();
        });
    });

    root.classList.add('bulk--js');
    document.body.classList.add('bulk-ready');
    // A page restored from the back/forward cache keeps its ticks.
    window.addEventListener('pageshow', sync);
    sync();
})();
