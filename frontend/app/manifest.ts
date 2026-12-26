import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "CampusOS",
    short_name: "CampusOS",
    description: "CampusOS student portal for PSG College of Technology",
    start_url: "/",
    display: "standalone",
    background_color: "#090A10",
    theme_color: "#6E8BFF",
    icons: [
      {
        src: "/icon.svg",
        sizes: "any",
        type: "image/svg+xml",
      },
    ],
  };
}
