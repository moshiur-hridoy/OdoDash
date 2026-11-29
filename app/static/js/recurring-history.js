(() => {
    const options = document.getElementById('past-options');
    if (options) {
        const form = options.form;
        const start = form.elements.start_date;
        const amount = form.elements.amount;
        const submitLabel = form.querySelector('.form-actions button[type="submit"] span:last-child');
        const originalLabel = submitLabel.textContent;
        function refresh() {
            const past = start.value && start.value < options.dataset.today;
            options.hidden = !past;
            if (!past) options.querySelector('[value="skip"]').checked = true;
            const preview = past && form.elements.history_action.value === 'preview';
            amount.required = Boolean(preview);
            submitLabel.textContent = preview ? options.dataset.preview : originalLabel;
        }
        start.addEventListener('input', refresh);
        form.addEventListener('change', refresh);
        window.addEventListener('pageshow', refresh);
        refresh();
    }

    const preview = document.getElementById('past-preview');
    if (!preview) return;
    const submit = preview.querySelector('button[type="submit"]');
    const grouping = preview.dataset.grouping || 'none';
    const places = Number(preview.dataset.decimals || 2);
    const number = new Intl.NumberFormat(grouping === 'period' ? 'de-DE' : 'en-US', {
        useGrouping: grouping !== 'none', minimumFractionDigits: places, maximumFractionDigits: places
    });
    function totalLabel(count) {
        let value = number.format(count * Number(preview.dataset.amount));
        if (grouping === 'space') value = value.replaceAll(',', '\u202f');
        return preview.dataset.currency + ' ' + value;
    }
    function refresh() {
        for (const year of preview.querySelectorAll('[data-year]')) {
            const eligible = [...year.closest('fieldset').querySelectorAll('[name="payment_date"]:not([data-match])')];
            const selected = eligible.filter(box => box.checked).length;
            year.disabled = !eligible.length;
            year.checked = selected > 0 && selected === eligible.length;
            year.indeterminate = selected > 0 && selected < eligible.length;
        }
        const count = preview.querySelectorAll('[name="payment_date"]:checked').length;
        submit.disabled = count === 0;
        submit.querySelector('span').textContent = preview.dataset.summary
            .replace('{count}', count).replace('{total}', totalLabel(count));
    }
    preview.addEventListener('change', event => {
        if (event.target.matches('[data-year]')) {
            const group = event.target.closest('fieldset');
            for (const box of group.querySelectorAll('[name="payment_date"]:not([data-match])')) {
                box.checked = event.target.checked;
            }
        }
        refresh();
    });
    window.addEventListener('pageshow', refresh);
    refresh();
})();
