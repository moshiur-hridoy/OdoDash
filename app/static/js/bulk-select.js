/*
 * Row selection for bulk actions (templates/bulk/_select.html).
 *
 * [data-bulk] wraps one list. The script tracks what is ticked and shows the
 * action bar; the form posts the ticked ids, or all_matching=1 for every record
 * the current filters match. Edit, move and delete then open in a dialog over
 * the list.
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
        starters.forEach(function (button) {
            var label = button.querySelector('span');
            if (label) label.textContent = button.getAttribute(on ? 'data-label-done' : 'data-label-start') || label.textContent;
            button.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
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
            // The same button leaves select mode, dropping the ticks.
            if (selecting) {
                setSelecting(false);
                return tickPage(false);
            }
            setSelecting(true);
            sync();
        });
    });

    // Without <dialog> or fetch the form is posted as it is, and the review
    // page does the same job.
    var dialog = root.querySelector('[data-bulk-dialog]');
    if (dialog && dialog.showModal && bar.requestSubmit && window.fetch) setUpDialog();

    function setUpDialog() {
        var opener = null;
        var busy = false;
        var touched = false;
        var pressedOutside = false;
        var plain = false;

        // getAttribute, because the forms have fields named "action".
        function send(form, submitter) {
            var data = new URLSearchParams(new FormData(form));
            if (submitter) data.append(submitter.name, submitter.value);
            return fetch(form.getAttribute('action'), {
                method: 'POST', body: data, headers: { 'X-Bulk-Dialog': '1' }
            });
        }

        var askedAt = 0;

        // The edit fields that would change something, as the second step lists them.
        function changes(form) {
            var fields = form.querySelectorAll('[data-bulk-fields] :is(input, select)');
            return Array.prototype.reduce.call(fields, function (list, field) {
                if (!field.value.trim()) return list;
                var value = field.options ? field.options[field.selectedIndex].text : field.value.trim();
                // Picking the value every record already has changes nothing.
                if (value === field.getAttribute('data-same')) return list;
                var label = form.querySelector('label[for="' + field.id + '"]');
                var unless = field.getAttribute('data-clears-unless');
                return list.concat({
                    label: label ? label.textContent.trim() : field.name,
                    value: value,
                    from: field.getAttribute('data-from'),
                    back: field.getAttribute('data-back'),
                    note: unless && field.value !== unless ? field.getAttribute('data-clears-note') : ''
                });
            }, []);
        }

        function add(parent, tag, text, name) {
            var element = parent.appendChild(document.createElement(tag));
            if (text) element.textContent = text;
            if (name) element.className = name;
            return element;
        }

        function confirming(on) {
            var form = dialog.querySelector('form');
            form.querySelector('[data-bulk-fields]').hidden = on;
            form.querySelector('[data-bulk-confirm]').hidden = !on;
            var actions = form.querySelector('.ds-dialog__actions');
            actions.querySelector('[data-bulk-cancel]').hidden = on;
            actions.querySelector('[data-bulk-back]').hidden = !on;
            actions.querySelector('button[type="submit"]').hidden = on;
            actions.querySelector('[data-bulk-final]').hidden = !on;
            if (!on) return actions.querySelector('button[type="submit"]').focus();
            askedAt = Date.now();
            var list = form.querySelector('[data-bulk-changes]');
            list.textContent = '';
            changes(form).forEach(function (change) {
                var row = add(list, 'div');
                add(row, 'dt', change.label);
                var detail = add(row, 'dd');
                var values = add(detail, 'p', '', 'bulk-changes__values');
                if (change.from) {
                    add(values, 'span', change.from, 'bulk-changes__from');
                    add(values, 'span', '\u2192', 'bulk-changes__arrow');
                }
                add(values, 'strong', change.value);
                if (change.note) add(detail, 'p', change.note, 'bulk-changes__note');
                if (change.back) add(detail, 'p', change.back, 'bulk-changes__back');
            });
            // Enter pressed twice must land on the way back, not on the change.
            actions.querySelector('[data-bulk-back]').focus();
        }

        function onSecondStep() {
            var step = dialog.querySelector('[data-bulk-confirm]');
            return !!step && !step.hidden;
        }

        // Update and Move wait until there is something to change.
        function gate() {
            var form = dialog.querySelector('form');
            var button = form && form.querySelector('button[type="submit"]');
            if (!button) return;
            var kind = form.getAttribute('data-bulk-kind');
            var ready = true;
            if (kind === 'move') ready = !!form.querySelector('input[name="vehicle_id"]:checked');
            if (kind === 'edit') ready = changes(form).length > 0;
            button.disabled = !ready;
        }

        function show(html) {
            dialog.innerHTML = html;
            touched = false;
            gate();
            if (!dialog.open) dialog.showModal();
            // On a touch screen, focusing a field would raise the keyboard.
            var field = window.matchMedia('(pointer: fine)').matches &&
                dialog.querySelector('.bulk-review__body :is(input, select):not([disabled])');
            var target = dialog.querySelector('[role="alert"]') ||
                dialog.querySelector('[data-bulk-kind="delete"] [data-bulk-cancel]') ||
                field || dialog.querySelector('.ds-dialog__title');
            if (target) target.focus();
        }

        function close() {
            if (!busy) dialog.close();
        }

        bar.addEventListener('submit', function (event) {
            var button = event.submitter;
            if (plain || !button) return;
            event.preventDefault();
            if (busy) return;
            busy = true;
            opener = button;
            button.setAttribute('aria-busy', 'true');
            // Nothing has changed yet, so on any surprise post the form for real.
            function postPlainly() {
                plain = true;
                bar.requestSubmit(button);
                plain = false;
            }
            send(bar, button).then(function (response) {
                var next = response.headers.get('X-Bulk-Redirect');
                if (next) return window.location.assign(next);
                if (!response.ok || response.redirected) return postPlainly();
                return response.text().then(show);
            }).catch(postPlainly).then(function () {
                busy = false;
                button.removeAttribute('aria-busy');
            });
        });

        dialog.addEventListener('submit', function (event) {
            event.preventDefault();
            if (busy) return;
            if (event.target.querySelector('[data-bulk-confirm]')) {
                if (!onSecondStep()) return changes(event.target).length ? confirming(true) : undefined;
                // The second click of a double click is not a confirmation.
                if (Date.now() - askedAt < 500) return;
            }
            busy = true;
            var button = event.target.querySelector('button[type="submit"]:not([hidden])');
            button.disabled = true;
            button.setAttribute('aria-busy', 'true');
            // The change may have been made even if the answer is unreadable, so
            // never send it twice: reload and show what is there.
            function reload() { window.location.reload(); }
            send(event.target).then(function (response) {
                var next = response.headers.get('X-Bulk-Redirect');
                if (next) return window.location.assign(next);
                if (response.status !== 422) return reload();
                return response.text().then(function (html) {
                    busy = false;
                    show(html);
                });
            }).catch(reload);
        });

        dialog.addEventListener('input', function () { touched = true; });
        ['input', 'change'].forEach(function (type) {
            dialog.addEventListener(type, function () { if (!busy) gate(); });
        });
        dialog.addEventListener('pointerdown', function (event) { pressedOutside = event.target === dialog; });
        dialog.addEventListener('click', function (event) {
            if (event.target.closest('[data-bulk-back]')) return confirming(false);
            if (event.target.closest('[data-bulk-close]')) {
                event.preventDefault();
                return close();
            }
            // A stray click outside must not throw away what was filled in.
            if (event.target === dialog && pressedOutside && !touched) close();
        });
        dialog.addEventListener('cancel', function (event) {
            if (busy) return event.preventDefault();
            if (!onSecondStep()) return;
            event.preventDefault();
            confirming(false);
        });
        dialog.addEventListener('close', function () {
            dialog.innerHTML = '';
            if (opener) opener.focus();
        });
        // Coming back through the history must not show a half-finished dialog.
        window.addEventListener('pageshow', function (event) {
            if (!event.persisted) return;
            busy = false;
            if (dialog.open) dialog.close();
        });
    }

    root.classList.add('bulk--js');
    document.body.classList.add('bulk-ready');
    // A page restored from the back/forward cache keeps its ticks.
    window.addEventListener('pageshow', sync);
    sync();
})();
