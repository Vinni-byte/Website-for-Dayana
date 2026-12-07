const code = window.location.hash.slice(1);
if (/^[A-Za-z0-9_-]{43}$/.test(code)) {
  document.getElementById("setup-code").value = code;
  window.history.replaceState(null, "", window.location.pathname);
  document.getElementById("password").focus();
}
