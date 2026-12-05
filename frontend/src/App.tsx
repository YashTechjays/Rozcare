import { Route, Routes } from 'react-router'
import Call from './pages/Call.tsx'
import Console from './pages/Console.tsx'

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Console />} />
      <Route path="/call/:elderId" element={<Call />} />
    </Routes>
  )
}
