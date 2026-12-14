import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Send } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useState } from "react";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import { Banner, Button } from "@/components";
import { ME_KEY } from "@/features/auth/session";

export const TELEGRAM_POLL_MS = 3000;

/** The one-time Telegram link (BOT-01; UI-UX §4.3): Open Telegram, a QR code from
    768 px, and polling GET /me every 3 s until the bot reports the chat linked. A
    new link replaces the old one after its 10 minutes. */
export function TelegramConnect() {
  const client = useQueryClient();
  const [expired, setExpired] = useState(false);
  const deepLink = useQuery({
    queryKey: ["telegram-link"],
    queryFn: () => unwrap(api.POST("/api/v1/telegram/link")),
    staleTime: Infinity,
    gcTime: 0,
  });

  useEffect(() => {
    const timer = setInterval(() => {
      void client.invalidateQueries({ queryKey: ME_KEY });
    }, TELEGRAM_POLL_MS);
    return () => {
      clearInterval(timer);
    };
  }, [client]);

  useEffect(() => {
    if (!deepLink.data) return;
    const timer = setTimeout(() => {
      setExpired(true);
    }, deepLink.data.expires_in_s * 1000);
    return () => {
      clearTimeout(timer);
    };
  }, [deepLink.data]);

  if (deepLink.isError) {
    return <Banner tone="error">Something went wrong. Please try again.</Banner>;
  }
  if (expired) {
    return (
      <Button
        variant="secondary"
        onClick={() => {
          setExpired(false);
          void deepLink.refetch();
        }}
      >
        Get a new link
      </Button>
    );
  }
  if (!deepLink.data) return null;
  return (
    <div className="flex flex-col gap-3">
      <a
        href={deepLink.data.deep_link}
        target="_blank"
        rel="noopener noreferrer"
        className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-input bg-primary px-4 font-semibold text-on-primary md:w-auto md:self-start"
      >
        <Send aria-hidden="true" size={20} />
        Open Telegram
      </a>
      <div className="hidden md:block">
        <QRCodeSVG
          value={deepLink.data.deep_link}
          size={176}
          title="QR code to open the bot in Telegram"
          className="rounded-input border border-border bg-white p-2"
        />
      </div>
      <p className="text-small text-text-muted">This link works once and expires in 10 minutes.</p>
      <p role="status" className="inline-flex items-center gap-2 text-small">
        <Loader2 aria-hidden="true" size={16} className="animate-spin" />
        Waiting for Telegram…
      </p>
    </div>
  );
}
