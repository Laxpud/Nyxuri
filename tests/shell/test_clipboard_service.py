"""Tests for clipboard service contract."""

import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.utils import TempEnv

REPO_ROOT = Path(__file__).resolve().parents[2]
SHELL_DIR = REPO_ROOT / "shell"


class ClipboardContractTests(unittest.TestCase):
    def setUp(self):
        self.ctx = TempEnv()
        self.ctx.__enter__()

    def tearDown(self):
        self.ctx.__exit__(None, None, None)

    def test_qml_error_codes_and_i18n(self):
        """Verify that ClipboardService.qml has all cliphist error codes mapped and localized in zh_CN.toml."""
        qml_path = SHELL_DIR / "services" / "ClipboardService.qml"
        self.assertTrue(qml_path.exists(), "ClipboardService.qml must exist")
        qml_content = qml_path.read_text(encoding="utf-8")

        expected_codes = [
            "cliphist_list_failed",
            "cliphist_store_failed",
            "cliphist_delete_failed",
            "cliphist_clear_failed",
            "cliphist_unavailable",
            "cliphist_watcher_inactive",
        ]
        for code in expected_codes:
            self.assertIn(
                code,
                qml_content,
                f"ClipboardService.qml must map error code {code}",
            )

        # Check zh_CN.toml translations
        zh_toml_path = SHELL_DIR / "commons" / "i18n" / "zh_CN.toml"
        self.assertTrue(zh_toml_path.exists(), "zh_CN.toml must exist")
        zh_toml_content = zh_toml_path.read_text(encoding="utf-8")

        expected_strings = [
            "Unable to read clipboard history",
            "Unable to store clipboard entry",
            "Unable to delete clipboard entry",
            "Unable to clear clipboard history",
        ]
        for text in expected_strings:
            self.assertIn(
                f'"{text}" =',
                zh_toml_content,
                f"zh_CN.toml must provide translation for '{text}'",
            )

    @unittest.skipUnless(shutil.which("node"), "Node required for clipboard state tests")
    def test_clipboard_list_results_and_start_failure(self):
        source = (SHELL_DIR / "services/ClipboardService.qml").read_text()
        functions = "\n".join(re.findall(r"^    (function \w+\([^)]*\) \{.*?^    \})", source, re.S | re.M))
        page = (SHELL_DIR / "plugins/settings/ShellPage.qml").read_text()
        start = page.index("subtext: {", page.index('label: I18n.tr("Clipboard history")'))
        subtext = page[start + len("subtext: "):page.index("\n            }", start) + len("\n            }")]
        script = "const assert = require('node:assert/strict');\n" + functions + "\nfunction summary() " + subtext + "\n" + """
const I18n = {tr: value => value};
String.prototype.arg = function(arg) { return this.replace('%1', arg); };
const listProcess = {running: false};
const root = {commandName:'mock key', unknownDependencies, hasBooleans, validListResponse, parseResponse,
              responseHasCurrentCapabilities, normalizedError, backendError, pruneDetails, finalizeListIfReady,
              applyListResponse, stopProcessWatchdog, _watchdogKinds:[], revision:0, startFailed:-2, timedOut:-3};
const ClipboardService = root;
const deps = {cliphist:true, wlCopy:false, wlPaste:true};
const capabilities = {inspect:true, preview:true, mimeRestore:true, mimeAwareStore:true};
const valid = {schemaVersion:1, command:'clipboard.list', ok:true, available:true, canList:true,
               canRestore:false, watcherRunning:true, entries:[{id:'12'}], error:null, dependencies:deps, capabilities};
const unknown = {cliphist:null, wlCopy:null, wlPaste:null};
for (const bad of [[], {...valid, schemaVersion:2}, {...valid, command:'clipboard.config'}, {...valid, ok:1},
                   {...valid, available:'false'}, {...valid, entries:[null]}, {...valid, canRestore:null},
                   {...valid, dependencies:{cliphist:true, wlCopy:'false', wlPaste:true}},
                   {...valid, dependencies:{cliphist:true, wlCopy:true}}, {...valid, capabilities:{...capabilities, inspect:1}}]) {
    applyListResponse(JSON.stringify(valid), 0);
    assert.deepEqual(root.dependencies, deps); assert.equal(summary(), 'cliphist ✓ · wl-copy ✗ · wl-paste ✓');
    applyListResponse(JSON.stringify(bad), 0);
    assert.deepEqual(root.dependencies, unknown); assert.equal(root.error.code, 'invalid_clipboard_response');
    assert.equal(root.available, null); assert.deepEqual(root.entries, []);
    assert.ok(summary().startsWith('cliphist ? · wl-copy ? · wl-paste ?'));
}
applyListResponse(JSON.stringify({...valid, capabilities:{...capabilities, inspect:false}}), 0);
assert.deepEqual(root.dependencies, deps); assert.equal(root.error.code, 'clipboard_capability_missing');
applyListResponse(JSON.stringify({...valid, ok:false, available:false, canList:false,
                  entries:[], error:{code:'cliphist_list_failed'}}), 1);
assert.equal(root.available, true); assert.equal(root.canList, true); assert.equal(root.canRestore, false);
for (const [exit, code] of [[root.startFailed, 'clipboard_backend_start_failed'],
                            [root.timedOut, 'clipboard_backend_timeout'], [127, 'clipboard_backend_failed']]) {
    root.loading = true;
    finishFailedProcess('list', exit);
    assert.deepEqual(root.dependencies, unknown); assert.equal(root.error.code, code); assert.equal(root.loading, false);
    assert.ok(summary().includes('wl-copy ?')); assert.ok(summary().includes(root.error.message));
    assert.ok(summary().includes('mock key'));
}
"""
        argv = [shutil.which("node"), "-"]
        with patch("subprocess.run", wraps=subprocess.run) as run:
            result = subprocess.run(argv, input=script, text=True, capture_output=True, timeout=10, cwd=self.ctx.home)
        self.assertEqual(run.call_args.args[0], argv)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

