// Inspect the current step without credentials. Only fill the expected step,
// rechecking the destination and inputs in the same browser task.
({origin, step, user, password}) => {
    if (document.readyState === 'loading') return 'waiting';
    const google = location.origin === 'https://accounts.google.com';
    const visible = e => e.checkVisibility({visibilityProperty:true, opacityProperty:true}) &&
        e.offsetWidth && e.offsetHeight;
    const editable = e => visible(e) && !e.matches(':disabled') && !e.readOnly;
    const inputs = [...document.querySelectorAll('input')];
    const fields = inputs.filter(editable);
    const passwords = fields.filter(e => e.type === 'password' && !(google && e.name === 'hiddenPassword'));
    const p = passwords[0];
    if (google && /\/[^/]*(?:rejected|denied)(?:\/|$)/i.test(location.pathname)) return 'rejected';
    const challenge = [...document.querySelectorAll(
        'iframe[title*="captcha" i], iframe[title*="challenge" i], #challenge-form, [data-sitekey], ' +
        'input[autocomplete~="one-time-code"], input[name=otp i], input[name=totp i], #totpPin, #idvPin, #ootpPin'
    )].some(visible);
    if (challenge || (google && /\/challenge\/(?!pwd(?:\/|$))/.test(location.pathname)))
        return 'challenge';
    if (passwords.length > 1 || p?.autocomplete.includes('new-password')) return 'unsafe';
    const candidates = fields.filter(e => (!p || e.form === p.form) &&
        ['email','text','tel'].includes(e.type) && !e.autocomplete.includes('one-time-code'));
    const named = candidates.filter(e => e.type === 'email' ||
        /email|identifier|login|user/i.test([e.autocomplete, e.name, e.id, e.placeholder, e.ariaLabel].join(' ')));
    const users = named.length ? named : (p ? candidates : []);
    const u = users.length === 1 ? users[0] : null;
    const field = p || u;
    if (!field) {
        if (inputs.some(e => e.type === 'password' && (e.value || visible(e)))) return 'waiting';
        return document.body?.innerText.trim() ? 'empty' : 'waiting';
    }
    if (location.protocol !== 'https:' || location.origin !== origin || users.length > 1) return 'unsafe';
    const form = field.form;
    // Google's submit button is named "action", hiding form.action.
    const attr = name => Object.getOwnPropertyDescriptor(HTMLFormElement.prototype, name).get.call(form);
    const safe = () => location.origin === origin && field.isConnected && editable(field) &&
        field.form === form && (!form || new URL(attr('action')).origin === origin) &&
        ![...document.querySelectorAll('button[formaction],input[formaction]')].some(
            e => e.form === form && new URL(e.formAction).origin !== origin);
    if (!safe()) return 'unsafe';
    const kind = p ? 'password' : 'username';
    if (!step || step !== kind) return kind;
    if (p && (p.value || !password)) return 'unsafe';
    if (!p && !user) return 'missing-user';
    if (google && p) {
        const account = document.querySelector('[data-identifier]')?.getAttribute('data-identifier');
        if (account && user?.includes('@') && account.toLowerCase() !== user.toLowerCase()) return 'account';
    }
    const set = (e,v) => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,v);
        e.dispatchEvent(new Event('input',{bubbles:true}));
        e.dispatchEvent(new Event('change',{bubbles:true}));
    };
    if (u && user && u.value !== user) {
        u.focus();
        if (!safe() || !u.isConnected || u.form !== form) return 'unsafe';
        set(u,user);
    }
    if (p) p.focus();
    if (!safe() || (p && p.type !== 'password')) return 'unsafe';
    if (p) {
        // Keep the release guard effective if a site's own reveal button changes the input type.
        p.setAttribute('data-pilot-password', '');
        set(p,password);
    }

    // Only advance an unambiguous login action. Never submit a password via GET.
    const next = p ? '#passwordNext' : '#identifierNext';
    const actions = [...document.querySelectorAll('button, input[type=submit], [role=button]')]
        .filter(e => visible(e) && !e.matches(':disabled, [aria-disabled=true]') &&
            (e.form === form || (google && e.closest(next))) &&
            ((google && e.closest(next)) || /^(next|continue|weiter|fortfahren|log ?in|sign ?in|anmelden|einloggen)$/i
                .test((e.innerText || e.value || e.ariaLabel || '').trim())));
    if (actions.length !== 1 || !safe() || field.value !== (p ? password : user)) return 'filled';
    const button = actions[0];
    if (form && button.type === 'submit') {
        const method = button.hasAttribute('formmethod') ? button.formMethod : attr('method');
        const target = button.hasAttribute('formtarget') ? button.formTarget : attr('target');
        if ((p && method !== 'post') || (target && target !== '_self')) return 'filled';
    }
    button.click();
    return 'submitted';
}
