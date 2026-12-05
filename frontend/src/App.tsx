import { Route, Routes } from 'react-router'
import Call from './pages/Call.tsx'
import Console from './pages/Console.tsx'
import Tests from './pages/Tests.tsx'

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Console />} />
      <Route path="/call/:elderId" element={<Call />} />
      <Route path="/tests" element={<Tests />} />
    </Routes>
  )
}
