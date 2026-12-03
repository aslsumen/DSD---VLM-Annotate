import { Notice, PageHeader } from "../components/ui";

export function ExportPage() {
  return (
    <div className="page page--medium">
      <PageHeader title="Export" back={{ href: "#/", label: "Datasets" }} />
      <Notice title="Dataset export is unavailable">
        The server currently supports exports for legacy projects only.
      </Notice>
    </div>
  );
}
