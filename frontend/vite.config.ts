import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const API = 'http://127.0.0.1:8000' // 127.0.0.1: the Python server listens on IPv4 only

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Python patient API (python run.py, vip/server.py). Keeps the OpenAI key on the server.
    // The server refuses requests from other websites by comparing Origin with Host; through this proxy the
    // page is the app's own, so it is presented as coming from the server. Requests that a browser marks
    // cross-site (Sec-Fetch-Site) are still refused by the server.
    proxy: { '/api': { target: API, changeOrigin: true, headers: { origin: API } } },
  },
})
