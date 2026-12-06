import { Route, Routes } from 'react-router'
import Call from './pages/Call.tsx'
import Console from './pages/Console.tsx'
import Person from './pages/Person.tsx'
import Tests from './pages/Tests.tsx'

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Console />} />
      <Route path="/call/:elderId" element={<Call />} />
      <Route path="/people/:elderId" element={<Person />} />
      <Route path="/tests" element={<Tests />} />
    </Routes>
  )
}
