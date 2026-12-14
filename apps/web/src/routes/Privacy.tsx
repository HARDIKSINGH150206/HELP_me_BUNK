import { usePageTitle } from "@/lib/usePageTitle";

// UI-UX §4.8, SRS PRIV-01, PRIV-02, ACC-01…03, §6.4. P8-06 finalises this text with
// legal advice (DPDP Act 2023) and fills in the contact address.
export const LAST_UPDATED = "14 December 2026";
const CONTACT: string | null = null;

/** The privacy notice: what we collect, why, where, for how long, who sees it, and
    how to export or delete it. Public. */
export function Privacy() {
  usePageTitle("Privacy");
  return (
    <article className="mx-auto flex max-w-[680px] flex-col gap-6 text-body">
      <header>
        <h1 className="text-h1">Privacy notice</h1>
        <p className="text-small text-text-muted">Last updated {LAST_UPDATED}</p>
      </header>

      <section aria-labelledby="what">
        <h2 id="what" className="text-h2">
          What we collect
        </h2>
        <ul className="mt-2 flex list-disc flex-col gap-1 pl-5">
          <li>Your username, email and a scrambled (hashed) form of your password.</li>
          <li>
            From the college ERP, only: your subjects (course codes and names), attendance counts,
            semester dates, holidays and class times, plus the ERP&apos;s internal ID numbers for
            your account, which we use to fetch them.
          </li>
          <li>
            If you connect Telegram: your Telegram chat ID and your alert and briefing settings.
          </li>
          <li>Which days you used the app, to count how many students use it.</li>
        </ul>
        <p className="mt-2">
          We never read or keep your marks, fees, results or personal details from the ERP.
        </p>
      </section>

      <section aria-labelledby="password">
        <h2 id="password" className="text-h2">
          Your ERP password
        </h2>
        <p className="mt-2">
          Your ERP password travels over HTTPS and is encrypted by our server as soon as it
          arrives, so that only our ERP worker can read it, to sign in to the ERP for you. Depending on how this service is set up, it is
          either used once and thrown away (you enter it again when the ERP session runs out) or
          kept encrypted so we can refresh your attendance on a schedule. It is never shown to
          anyone, and never written to logs.
        </p>
      </section>

      <section aria-labelledby="why">
        <h2 id="why" className="text-h2">
          Why
        </h2>
        <p className="mt-2">
          Only to show you how many classes you can skip in each subject and still stay above your
          target, here and in Telegram. We don&apos;t sell, share or advertise with your data.
        </p>
      </section>

      <section aria-labelledby="who">
        <h2 id="who" className="text-h2">
          Who can see it
        </h2>
        <p className="mt-2">
          Only you. The person running this service sees totals only (for example, how many syncs
          worked in the last hour), never your attendance or subjects.
        </p>
      </section>

      <section aria-labelledby="where">
        <h2 id="where" className="text-h2">
          Where it is stored
        </h2>
        <p className="mt-2">
          On the service&apos;s own server, in a database that only the service can reach. Everything
          you send and receive travels over HTTPS.
        </p>
      </section>

      <section aria-labelledby="how-long">
        <h2 id="how-long" className="text-h2">
          How long we keep it
        </h2>
        <ul className="mt-2 flex list-disc flex-col gap-1 pl-5">
          <li>Your account, subjects, attendance and calendar: until you unlink or delete.</li>
          <li>Daily attendance history, activity days and the security log: 365 days.</li>
          <li>Sync records: 30 days. Server logs: 14 days.</li>
          <li>Sign-in sessions: 7 days without use, 30 days at most.</li>
          <li>Raw ERP responses: never stored.</li>
        </ul>
      </section>

      <section aria-labelledby="rights">
        <h2 id="rights" className="text-h2">
          Download or delete your data
        </h2>
        <ul className="mt-2 flex list-disc flex-col gap-1 pl-5">
          <li>
            <strong>Download:</strong> Settings → Your data → Download my data gives you a file of
            everything we store about you.
          </li>
          <li>
            <strong>Unlink the ERP:</strong> Settings → ERP → Unlink deletes your subjects,
            attendance and calendar at once.
          </li>
          <li>
            <strong>Delete your account:</strong> Settings → Your data → Delete account. Your ERP
            data and Telegram link go at once; everything else within 7 days.
          </li>
        </ul>
      </section>

      <section aria-labelledby="contact">
        <h2 id="contact" className="text-h2">
          Contact
        </h2>
        <p className="mt-2">
          {CONTACT ?? "A contact address for privacy questions will be added here before launch."}
        </p>
      </section>
    </article>
  );
}
