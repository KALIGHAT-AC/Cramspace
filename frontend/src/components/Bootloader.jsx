import { LoaderCircle } from 'lucide-react';
import bootloaderImage from '../assets/BL.jpg';

export default function Bootloader() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-gradient-to-br from-green-900 via-black to-green-800 px-5 text-white" role="status" aria-label="Loading CramSpace">
      <div className="flex flex-col items-center text-center">
        <img src={bootloaderImage} alt="" className="mb-5 h-20 w-20 rounded-xl object-contain shadow-lg shadow-green-950/40" />
        <h1 className="text-3xl font-bold tracking-tight text-green-300">CramSpace</h1>
        <p className="mt-2 text-sm text-white/60">Ready when you are.</p>
        <LoaderCircle className="mt-6 h-5 w-5 animate-spin text-green-400 motion-reduce:animate-none" aria-hidden="true" />
      </div>
    </main>
  );
}
