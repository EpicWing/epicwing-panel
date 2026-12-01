// Texts for web hosting domains. No imports, so the tests can load it directly.

export type DomainStatus = "pending_dns" | "pending_cert" | "active" | "error" | "disabled";

export const STATUS_LABELS: Record<DomainStatus, string> = {
  pending_dns: "Waiting for DNS",
  pending_cert: "Getting certificate",
  active: "Active",
  error: "Certificate problem",
  disabled: "Turned off",
};

export const STATUS_HINTS: Record<DomainStatus, string> = {
  pending_dns: "The domain does not point to this server yet.",
  pending_cert: "DNS is fine. The certificate usually arrives within a few minutes.",
  active: "The domain works with HTTPS.",
  error: "The certificate could not be issued or renewed.",
  disabled: "Web hosting is turned off on this node.",
};

export function statusLabel(status: string): string {
  return STATUS_LABELS[status as DomainStatus] ?? status;
}

export function statusHint(status: string): string {
  return STATUS_HINTS[status as DomainStatus] ?? "";
}

export interface DnsCheck {
  ok: boolean;
  code: string;
  a: string[];
  aaaa: string[];
}

// Turns the result of a DNS check into a sentence that says what to do.
export function dnsMessage(check: DnsCheck, ipv4: string | null, ipv6: string | null): string {
  const target = ipv4 ?? "the address of the node";
  const found = (list: string[]) => list.join(", ");
  switch (check.code) {
    case "ok":
      return "The domain points to this server. The certificate is requested now.";
    case "no_a":
      return `The domain has no A record yet. Add one that points to ${target}.`;
    case "wrong_a":
      return `The A record points to ${found(check.a)}. Change it so that it points to ${target} only.`;
    case "wrong_aaaa":
      return ipv6
        ? `The AAAA record points to ${found(check.aaaa)}. Change it to ${ipv6} or delete it.`
        : `The AAAA record points to ${found(check.aaaa)}. Delete it.`;
    case "aaaa_without_ipv6":
      return "The domain has an AAAA record (IPv6), but this server has no IPv6 address. Delete the AAAA record.";
    case "lookup_failed":
      return "The DNS lookup did not work. Wait a few minutes and check again.";
    default:
      return "The DNS check did not pass. Check the records of the domain.";
  }
}

// Whole days until the date, negative when it is over.
export function daysLeft(iso: string, now: Date = new Date()): number {
  return Math.floor((new Date(iso).getTime() - now.getTime()) / 86_400_000);
}
