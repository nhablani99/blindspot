import { redirect } from "next/navigation";

// The dashboard is the signed-in home; `/` only forwards there.
export default function Home() {
  redirect("/dashboard");
}
