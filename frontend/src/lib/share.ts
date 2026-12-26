/** Turns the address of a share on a NAS or another computer into the text Docker needs to give it to a container. */
export interface Share { host: string; share: string; name: string; yaml: string }

/** The address as people copy it: \\nas\movies, //nas/movies or smb://nas/movies. */
export function readShare(address: string): Share | { problem: string } | null {
  const text = address.trim().replace(/^["']|["']$/g, "");
  if (!text) return null;
  if (/^[a-z]:/i.test(text)) return { problem: "That's a drive letter, which only this computer knows. In File Explorer, open This PC: the address of the share is in the drive's name, such as \\\\nas\\movies." };
  const parts = text.replace(/^smb:/i, "").replace(/\\/g, "/").split("/").filter(Boolean);
  if (!/^(smb:)?[\\/]{2}/i.test(text) || parts.length < 2) return { problem: "Write it like \\\\nas\\movies: the name or IP address of the NAS, then the shared folder." };
  if (/["$\n]/.test(text)) return { problem: "This address has a character that Docker can't take here (\" or $)." };
  const [host, ...rest] = parts;
  const share = rest.join("/");
  const name = rest[rest.length - 1].toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "share";
  const yaml = `services:
  transarr:
    volumes:
      - share-${name}:/media/${name}

volumes:
  share-${name}:
    driver: local
    driver_opts:
      type: cifs
      device: "//${host}/${share}"
      o: "addr=${host},username=\${SHARE_USER},password=\${SHARE_PASSWORD},iocharset=utf8,file_mode=0777,dir_mode=0777"
`;
  return { host, share, name, yaml };
}
