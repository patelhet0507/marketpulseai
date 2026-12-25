import { ShieldAlert } from "lucide-react";
import { Link } from "react-router-dom";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export default function ForbiddenPage({ requiredPermission }: { requiredPermission?: string }) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center">
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-bear">
            <ShieldAlert className="h-4 w-4" /> Access denied
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm text-muted">
          <p>Your role does not have permission to view this page.</p>
          {requiredPermission ? (
            <p className="font-mono text-xs text-ink">Required permission: {requiredPermission}</p>
          ) : null}
          <p className="text-xs">
            Permissions are enforced by the backend API; contact an administrator if you need access.
          </p>
          <Link to="/" className={buttonVariants({ variant: "secondary", size: "sm" })}>
            Return to overview
          </Link>
        </CardContent>
      </Card>
    </div>
  );
}
