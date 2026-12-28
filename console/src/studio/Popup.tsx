import type { ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";

export function Popup({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  return (
    <Dialog.Root open onOpenChange={(o) => !o && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="staff-shade" />
        <Dialog.Content
          className="studio staff-popup"
          aria-describedby={undefined}
        >
          <div className="s-between">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close className="s-icon" aria-label="关闭">
              <X />
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
