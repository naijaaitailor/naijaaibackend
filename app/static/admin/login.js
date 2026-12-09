(() => {
  const form = document.getElementById('login-form');
  const errorBox = document.getElementById('login-error');
  const submit = document.getElementById('login-submit');
  const pass = document.getElementById('password');
  const toggle = document.getElementById('password-toggle');
  document.getElementById('year').textContent = new Date().getFullYear();

  toggle.addEventListener('click', () => {
    const reveal = pass.type === 'password';
    pass.type = reveal ? 'text' : 'password';
    toggle.textContent = reveal ? 'Hide' : 'Show';
    toggle.setAttribute('aria-label', reveal ? 'Hide password' : 'Show password');
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    errorBox.textContent = '';
    submit.disabled = true;
    submit.firstElementChild.textContent = 'Verifying account…';
    try {
      const csrfResponse = await fetch('/admin/session/csrf', {credentials: 'same-origin', cache: 'no-store'});
      if (!csrfResponse.ok) throw new Error('Secure sign-in could not start. Refresh and try again.');
      const {csrf_token: csrf} = await csrfResponse.json();
      const response = await fetch('/admin/session/login', {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf},
        body: JSON.stringify({phone_number: form.phone_number.value.trim(), password: form.password.value}),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        if (response.status === 401) throw new Error('The phone number or password is incorrect.');
        if (response.status === 403) throw new Error('This account does not have administrator access.');
        if (response.status === 429) throw new Error('Too many sign-in attempts. Wait a little and try again.');
        throw new Error(data.detail || 'We could not sign you in. Please try again.');
      }
      window.location.replace('/admin/dashboard');
    } catch (error) {
      errorBox.textContent = error instanceof TypeError ? 'The administration service could not be reached. Try again shortly.' : error.message;
      submit.disabled = false;
      submit.firstElementChild.textContent = 'Continue securely';
    }
  });
})();
