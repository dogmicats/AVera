import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import fs from 'node:fs';
import path from 'node:path';

const averaTarget = process.env.AVERA_SERVER_TARGET || 'http://127.0.0.1:8780';

/**
 * Dual-mode entry plugin:
 * - Dev server: maps `/` and `/index.html` to `dev.html` so `apps/web/index.html` stays ready for FastAPI same-origin hosting.
 * - Build: compiles `dev.html` into `dist/index.html` (for Tauri 2 `frontendDist`) with stable entry asset names
 *   `assets/avera-app.js` and `assets/avera-app.css` referenced by `apps/web/index.html` via `./web/dist/assets/*`.
 */
function averaDualHostPlugin(): Plugin {
  return {
    name: 'avera-dual-host',
    configureServer(server) {
      server.middlewares.use((req, _res, next) => {
        if (req.url === '/' || req.url === '/index.html') {
          req.url = '/dev.html';
        }
        next();
      });
    },
    closeBundle() {
      const distDir = path.resolve(__dirname, 'dist');
      const devOut = path.join(distDir, 'dev.html');
      const idxOut = path.join(distDir, 'index.html');
      if (fs.existsSync(devOut)) {
        // FastAPI versions the stable entry with ?v=. A lazy import of the
        // unversioned entry would start a second root with a second React.
        const page = fs.readFileSync(devOut, 'utf8');
        const entry = page.match(/src="\.\/assets\/(chunk-app-[\w-]+\.js)"/)?.[1];
        if (!entry) throw new Error('Missing application entry');
        fs.writeFileSync(path.join(distDir, 'assets/avera-app.js'), `import "./${entry}";\n`);
        fs.writeFileSync(devOut, page.replace(`src="./assets/${entry}"`, 'src="./assets/avera-app.js"'));
        fs.renameSync(devOut, idxOut);
      }
    },
  };
}

export default defineConfig({
  base: './',
  plugins: [react(), tailwindcss(), averaDualHostPlugin()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  server: {
    host: true,
    port: Number(process.env.AVERA_WEB_PORT || 5173),
    strictPort: false,
    fs: {
      allow: [path.resolve(__dirname, '../..')],
    },
    // Preserve the browser-visible Host so authenticated writes pass the same-origin check.
    proxy: {
      '/api': {
        target: averaTarget,
        changeOrigin: false,
      },
      '/img': {
        target: averaTarget,
        changeOrigin: false,
      },
      '/mcp': {
        target: averaTarget,
        changeOrigin: false,
      },
      '/tokens.css': {
        target: averaTarget,
        changeOrigin: false,
      },
      '/logo.png': {
        target: averaTarget,
        changeOrigin: false,
      },
      '/userscript': {
        target: averaTarget,
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      input: path.resolve(__dirname, 'dev.html'),
      output: {
        entryFileNames: 'assets/chunk-app-[hash].js',
        chunkFileNames: 'assets/chunk-[name]-[hash].js',
        assetFileNames: (assetInfo) => {
          const name = assetInfo.names?.[0] || assetInfo.name || '';
          if (name.endsWith('.css')) return 'assets/avera-app.css';
          return 'assets/[name]-[hash][extname]';
        },
      },
    },
  },
});
