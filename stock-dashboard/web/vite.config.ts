import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 용어 원본(../screens/terms.json)을 함께 읽으므로 한 단계 위 폴더까지 연다
export default defineConfig({
  plugins: [react()],
  server: { host: '127.0.0.1', proxy: { '/api': 'http://127.0.0.1:8000' }, fs: { allow: ['..'] } },
})
