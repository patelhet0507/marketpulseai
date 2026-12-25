import { Compass } from "lucide-react";
import { Link } from "react-router-dom";
import { buttonVariants } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";

export default function NotFoundPage() {
  return (
    <div className="py-16">
      <EmptyState
        icon={<Compass className="h-5 w-5" />}
        title="Route not found"
        description="This page does not exist in the terminal."
        action={
          <Link to="/" className={buttonVariants({ variant: "secondary", size: "sm" })}>
            Back to overview
          </Link>
        }
      />
    </div>
  );
}
