import React from 'react';
import ReactDOM from 'react-dom/client';
import '@/styles/amane.css';
import App from './App';

// Auto-recover once when a freshly deployed server invalidates lazy chunk hashes on an open tab.
window.addEventListener('vite:preloadError', (event) => {
  const key = 'avera:chunk-reload-ts';
  try {
    const last = Number(window.sessionStorage.getItem(key) || 0);
    if (Date.now() - last > 15_000) {
      window.sessionStorage.setItem(key, String(Date.now()));
      event.preventDefault();
      window.location.reload();
    }
  } catch {
    // ignore storage restriction
  }
});

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
