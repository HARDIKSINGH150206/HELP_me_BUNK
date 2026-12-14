import { useState } from "react";

import { ApiError } from "@/api/errors";
import { Button, Dialog, PasswordField } from "@/components";

/** [token_only] "Enter your ERP password to refresh" (UI-UX §2.4, §4.4; ERP-08). The
    password goes to POST /erp/refresh and is never kept in the browser. */
export function PasswordDialog({
  open,
  onClose,
  onSubmit,
}: {
  open: boolean;
  onClose: () => void;
  onSubmit: (password: string) => Promise<void>;
}) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | undefined>(undefined);
  const [busy, setBusy] = useState(false);

  const close = () => {
    setPassword("");
    setError(undefined);
    onClose();
  };
  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (password === "") return;
    setBusy(true);
    try {
      await onSubmit(password);
      close();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Something went wrong. Please try again.",
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} title="Refresh your ERP session" onClose={close}>
      <form
        noValidate
        onSubmit={(e) => void submit(e)}
        className="flex flex-col gap-4"
      >
        <p className="text-small text-text-muted">
          Your ERP session expired. Enter your ERP password to refresh your
          attendance.
        </p>
        <PasswordField
          label="ERP password"
          autoComplete="off"
          value={password}
          error={error}
          onChange={(e) => {
            setPassword(e.currentTarget.value);
          }}
        />
        <Button type="submit" loading={busy} disabled={password === ""}>
          Refresh
        </Button>
      </form>
    </Dialog>
  );
}
