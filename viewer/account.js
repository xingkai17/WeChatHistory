'use strict';
const accountId = new URLSearchParams(location.search).get('account') || '';
const accountPrefix = accountId ? 'profile.' + accountId + '.' : '';
const profileStore = {
  getItem: (key) => localStorage.getItem(accountPrefix + key),
  setItem: (key, value) => localStorage.setItem(accountPrefix + key, value),
  removeItem: (key) => localStorage.removeItem(accountPrefix + key),
};
function profileKeys() {
  return Object.keys(localStorage)
    .filter((k) => k.startsWith(accountPrefix + 'wechat.'))
    .map((k) => k.slice(accountPrefix.length));
}
function archiveFetch(url, options) {
  if (accountId) options.headers['X-Archive-Profile'] = accountId;
  return fetch(url, options);
}
