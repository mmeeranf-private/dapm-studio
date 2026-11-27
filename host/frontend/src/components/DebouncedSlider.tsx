// SPDX-License-Identifier: MIT
import React, { useEffect, useRef, useState } from "react";

export interface DebouncedSliderProps {
  value: number;
  min: number;
  max: number;
  step: number;
  disabled?: boolean;
  onCommit: (nextValue: number) => void;
}

export const DebouncedSlider: React.FC<DebouncedSliderProps> = ({
  value,
  min,
  max,
  step,
  disabled = false,
  onCommit,
}) => {
  const [localVal, setLocalVal] = useState<number>(value);
  const timerRef = useRef<number | null>(null);
  const draggingRef = useRef<boolean>(false);

  useEffect(() => {
    if (!draggingRef.current) {
      setLocalVal(value);
    }
  }, [value]);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  const flushCommit = (val: number) => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    onCommit(val);
  };

  return (
    <input
      type="range"
      disabled={disabled}
      min={min}
      max={max}
      step={step}
      value={localVal}
      onChange={(e) => {
        const next = Number(e.target.value);
        draggingRef.current = true;
        setLocalVal(next);
        if (timerRef.current === null) {
          timerRef.current = window.setTimeout(() => {
            timerRef.current = null;
            onCommit(next);
          }, 120);
        }
      }}
      onPointerUp={() => {
        draggingRef.current = false;
        flushCommit(localVal);
      }}
      onKeyUp={() => {
        draggingRef.current = false;
        flushCommit(localVal);
      }}
      onBlur={() => {
        if (draggingRef.current) {
          draggingRef.current = false;
          flushCommit(localVal);
        }
      }}
    />
  );
};
