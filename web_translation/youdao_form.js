(function (text, embedded = false) {
    if (window.top !== window
        || location.origin !== "https://fanyi.youdao.com"
        || location.pathname !== "/"
        || location.hash !== "#/TextTranslate") {
        return "waiting";
    }

    const editor = document.querySelector('#TextTranslate .source #js_fanyi_input[contenteditable="true"]');
    if (!editor || !editor.getClientRects().length || typeof text !== "string" || !text.trim()) {
        return "waiting";
    }

    // The public text translation page's counter is hidden while the editor is empty.
    const websiteLimit = 5000;
    const original = text.replace(/\r\n?/g, "\n");
    if (original.length > websiteLimit) {
        return "too-long";
    }
    if (editor.innerText.trim()) {
        return "manual";
    }

    const bounds = editor.getBoundingClientRect();
    const right = Math.min(bounds.right, window.innerWidth);
    const bottom = Math.min(bounds.bottom, window.innerHeight);
    const left = Math.max(bounds.left, 0);
    const top = Math.max(bounds.top, 0);
    if (right <= left || bottom <= top || !editor.contains(document.elementFromPoint(
        (left + right) / 2, (top + bottom) / 2
    ))) {
        return "waiting";
    }

    editor.focus();
    if (document.activeElement !== editor) {
        return "manual";
    }

    let inputDispatched = false;
    const recordInput = (event) => {
        if (event.isTrusted) {
            inputDispatched = true;
        }
    };
    editor.addEventListener("input", recordInput);
    try {
        // Chromium's native editing operation gives the website its usual input event.
        document.execCommand("insertText", false, original);
    } catch {
        // Some hosts may disable native editing commands.
    } finally {
        editor.removeEventListener("input", recordInput);
    }

    const visibleSpaces = (value) => value.replace(/\u00a0/g, " ");
    if (inputDispatched && visibleSpaces(editor.innerText) === visibleSpaces(original)) {
        if (embedded) {
            document.documentElement.classList.add("youdao-result-only");
        }
        return "submitted";
    }
    if (!inputDispatched && !editor.innerText.trim()) {
        editor.innerText = original;
    }
    return "manual";
})
