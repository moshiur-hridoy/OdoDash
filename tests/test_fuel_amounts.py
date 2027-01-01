"""Exercise the fuel form's amount calculation with the rendered handlers."""
import json
import re
import shutil
import subprocess

import pytest


def test_fuel_form_derives_volume_without_changing_total(auth_client, sample_vehicle):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is needed to run the fuel form JavaScript')

    html = auth_client.get('/fuel/new').get_data(as_text=True)
    script = next(script for script in re.findall(r'<script>(.*?)</script>', html, re.S)
                  if 'function calculateFuelAmounts()' in script)
    fields = {}
    for name in ('volume', 'price_per_unit', 'total_cost', 'discount_per_unit'):
        tag = re.search(r'<input\b[^>]*\bid="' + name + r'"[^>]*>', html)[0]
        fields[name] = dict(re.findall(r'\b(value|max|oninput|onchange)="([^"]*)"', tag))

    result = subprocess.run([node, '-e', """
        const assert = require('node:assert/strict');
        const vm = require('node:vm');
        const { fields, script } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
        const document = {
            getElementById: name => fields[name],
            addEventListener() {},
            querySelector() { return null; }
        };
        const context = vm.createContext({ document, parseDecimal: parseFloat });
        vm.runInContext(script, context);
        function enter(name, value) {
            const field = fields[name];
            field.value = value;
            if (field.oninput) vm.runInContext(field.oninput, context);
            vm.runInContext(field.onchange, context);
        }

        enter('total_cost', '1000.00');
        enter('price_per_unit', '165.000');
        assert.equal(fields.volume.value, '6.061');
        assert.equal(fields.total_cost.value, '1000.00');
        enter('total_cost', '825.00');
        assert.equal(fields.volume.value, '5.000');
        enter('discount_per_unit', '15.000');
        assert.equal(fields.volume.value, '5.500');
        assert.equal(fields.total_cost.value, '825.00');
        enter('discount_per_unit', '165.000');
        assert.equal(fields.volume.value, '');
        enter('discount_per_unit', '15.000');
        enter('volume', '7.000');
        assert.equal(fields.total_cost.value, '1050.00');
        enter('price_per_unit', '170.000');
        assert.equal(fields.volume.value, '7.000');
        assert.equal(fields.total_cost.value, '1085.00');
        enter('price_per_unit', '');
        enter('total_cost', '1225.00');
        assert.equal(fields.price_per_unit.value, '190.000');
        assert.equal(fields.total_cost.value, '1225.00');
    """], input=json.dumps({'fields': fields, 'script': script}), text=True,
        capture_output=True, timeout=10)

    assert result.returncode == 0, result.stderr
