import { useEffect } from "react";

/** Browser tab titles read "<Page> · Retriv". */
export function useTitle(page: string): void {
  useEffect(() => {
    document.title = `${page} · Retriv`;
  }, [page]);
}
