import type { Metadata } from 'next';
import './globals.css';

export const metadata: Metadata = {
  title: 'CityFlow — Bengaluru Multimodal Journey Planner',
  description: 'Fast, intelligent urban transit routing across Namma Metro, BMTC buses, and pedestrian networks.',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body>
        {children}
      </body>
    </html>
  );
}
