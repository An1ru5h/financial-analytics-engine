import React from 'react';
import sidwellLogoImg from '../assets/sidwell-logo.png';

export default function SidwellLogo({
  className = "w-8 h-8 shadow-xs",
  alt = "Sidwell Logo",
  onClick,
  title,
  style
}) {
  return (
    <img
      src={sidwellLogoImg}
      alt={alt}
      onClick={onClick}
      title={title}
      style={style}
      className={`object-cover select-none shrink-0 ${className}`}
    />
  );
}
