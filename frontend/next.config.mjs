/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // The dashboard is commonly opened at 127.0.0.1. Next 16 blocks its
  // development resources for that host unless it is explicitly allowed,
  // which leaves client components (including the login submit handler)
  // unhydrated.
  allowedDevOrigins: ["127.0.0.1"],
  async rewrites() {
    const target = process.env.DJANGO_INTERNAL_URL || "http://127.0.0.1:8000";
    return [{ source: "/api/:path*", destination: `${target}/api/:path*` }];
  }
};

export default nextConfig;
