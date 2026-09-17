import React from 'react';

/**
 * High-fidelity, vibrant Data Cloud & Cloud Warehouse vector icons
 */

export const DataCloudIcon = ({ className = "w-5 h-5", size = 20 }) => (
  <svg
    width={size}
    height={(size * 61) / 86}
    viewBox="0 0 86 61"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    className={className}
  >
    <defs>
      <linearGradient id="dataCloudGrad" x1="2" y1="2" x2="84" y2="59" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#38BDF8" />
        <stop offset="50%" stopColor="#2563EB" />
        <stop offset="100%" stopColor="#1D4ED8" />
      </linearGradient>
      <linearGradient id="dataCloudDiskGrad" x1="57" y1="31" x2="75" y2="53" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#67E8F9" />
        <stop offset="100%" stopColor="#3B82F6" />
      </linearGradient>
      <filter id="dataCloudGlow" x="-20%" y="-20%" width="140%" height="140%">
        <feDropShadow dx="0" dy="1" stdDeviation="1.5" floodColor="#2563EB" floodOpacity="0.3" />
      </filter>
    </defs>

    {/* Data cylinder / stack */}
    <path d="M66.0586 37.5997C71.0615 37.5997 75.1172 36.1223 75.1172 34.2998C75.1172 32.4774 71.0615 31 66.0586 31C61.0557 31 57 32.4774 57 34.2998C57 36.1223 61.0557 37.5997 66.0586 37.5997Z" stroke="url(#dataCloudDiskGrad)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M57 34.3008V49.7C57 50.5752 57.9544 51.4145 59.6532 52.0333C61.352 52.6522 63.6561 52.9998 66.0586 52.9998C68.4611 52.9998 70.7652 52.6522 72.464 52.0333C74.1628 51.4145 75.1172 50.5752 75.1172 49.7V34.3008" stroke="url(#dataCloudDiskGrad)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M57 42C57 42.8752 57.9544 43.7145 59.6532 44.3333C61.352 44.9522 63.6561 45.2998 66.0586 45.2998C68.4611 45.2998 70.7652 44.9522 72.464 44.3333C74.1628 43.7145 75.1172 42.8752 75.1172 42" stroke="url(#dataCloudDiskGrad)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />

    {/* Cloud body */}
    <path
      d="M65.5483 59H30.6952C25.3724 58.9986 20.1548 57.5276 15.6255 54.7513C11.0961 51.975 7.43351 48.0029 5.04689 43.2786C2.66028 38.5544 1.64368 33.2643 2.11071 27.9994C2.57773 22.7345 4.50998 17.7023 7.69153 13.4651C10.8731 9.22783 15.1786 5.95252 20.1269 4.00513C25.0753 2.05774 30.4715 1.51499 35.7126 2.43754C40.9538 3.36008 45.8333 5.71158 49.8059 9.22925C53.7786 12.7469 56.6879 17.2922 58.2087 22.3571H65.5483C70.442 22.3571 75.1353 24.2874 78.5956 27.7234C82.056 31.1593 84 35.8194 84 40.6786C84 45.5377 82.056 50.1978 78.5956 53.6338C75.1353 57.0697 70.442 59 65.5483 59Z"
      stroke="url(#dataCloudGrad)"
      strokeWidth="4"
      strokeLinecap="round"
      strokeLinejoin="round"
      filter="url(#dataCloudGlow)"
    />
  </svg>
);

export const SnowflakeLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <path d="M12 2V22M12 2L10 4.5M12 2L14 4.5M12 22L10 19.5M12 22L14 19.5" stroke="#29B5E8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M3.34 7L20.66 17M3.34 7L5.84 6.5M3.34 7L4.5 9.5M20.66 17L18.16 17.5M20.66 17L19.5 14.5" stroke="#29B5E8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M3.34 17L20.66 7M3.34 17L4.5 14.5M3.34 17L5.84 17.5M20.66 7L19.5 9.5M20.66 7L18.16 6.5" stroke="#29B5E8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <circle cx="12" cy="12" r="2.5" fill="#29B5E8" />
  </svg>
);

export const BigQueryLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect x="3" y="4" width="13" height="13" rx="2.5" fill="#4285F4" fillOpacity="0.15" stroke="#4285F4" strokeWidth="1.8" />
    <path d="M3 9H16M3 13H16M8 4V17M12 4V17" stroke="#4285F4" strokeWidth="1.2" strokeOpacity="0.6" />
    {/* BigQuery Magnifying Glass Overlay with Google Colors */}
    <circle cx="15.5" cy="14.5" r="4.5" fill="white" stroke="#EA4335" strokeWidth="2" />
    <circle cx="15.5" cy="14.5" r="2" fill="#FBBC04" />
    <path d="M19 18L22 21" stroke="#34A853" strokeWidth="2.5" strokeLinecap="round" />
  </svg>
);

export const PostgreSQLLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#336791" fillOpacity="0.12" />
    <path d="M12 4C7.58 4 4 7.58 4 12C4 15.54 6.3 18.55 9.5 19.6V17.2C8.6 16.8 8 15.9 8 14.8C8 13.5 9 12.5 10.3 12.5C10.7 12.5 11 12.6 11.3 12.8V7.5C11.3 6.7 12 6 12.8 6C13.6 6 14.3 6.7 14.3 7.5V11C14.7 10.7 15.2 10.5 15.8 10.5C17.5 10.5 18.8 11.8 18.8 13.5C18.8 14.6 18.2 15.5 17.3 16V19.8C19.8 18.6 21.5 16 21.5 12C21.5 7.58 17.92 4 13.5 4H12Z" fill="#336791" />
    <circle cx="10.5" cy="9.5" r="1" fill="#FFFFFF" />
  </svg>
);

export const DatabricksLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#FF3621" fillOpacity="0.1" />
    <path d="M12 3L3.5 7.8L12 12.6L20.5 7.8L12 3Z" fill="#FF3621" />
    <path d="M3.5 11.2L12 16L20.5 11.2L18 9.8L12 13.2L6 9.8L3.5 11.2Z" fill="#FF3621" fillOpacity="0.8" />
    <path d="M3.5 14.6L12 19.4L20.5 14.6L18 13.2L12 16.6L6 13.2L3.5 14.6Z" fill="#FF3621" fillOpacity="0.6" />
  </svg>
);

export const RedshiftLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#8C4FFF" fillOpacity="0.1" />
    <path d="M12 4L19 8V16L12 20L5 16V8L12 4Z" stroke="#8C4FFF" strokeWidth="1.8" strokeLinejoin="round" />
    <path d="M12 4V12M12 12V20M12 12L19 8M12 12L5 8" stroke="#8C4FFF" strokeWidth="1.8" strokeLinejoin="round" />
    <circle cx="12" cy="12" r="2.5" fill="#E7157B" />
  </svg>
);

export const CustomMartLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#4F46E5" fillOpacity="0.1" />
    <rect x="5" y="5" width="6" height="6" rx="1.5" fill="#6366F1" />
    <rect x="13" y="5" width="6" height="6" rx="1.5" fill="#818CF8" />
    <rect x="5" y="13" width="6" height="6" rx="1.5" fill="#818CF8" />
    <rect x="13" y="13" width="6" height="6" rx="1.5" fill="#4F46E5" />
    <circle cx="12" cy="12" r="1.5" fill="#FFFFFF" />
  </svg>
);

/**
 * Connector Logo Resolver Helper
 */
export const getConnectorLogo = (type, size = 24) => {
  switch (type) {
    case 'Snowflake':
      return <SnowflakeLogo size={size} />;
    case 'Google BigQuery':
      return <BigQueryLogo size={size} />;
    case 'PostgreSQL':
      return <PostgreSQLLogo size={size} />;
    case 'Databricks':
      return <DatabricksLogo size={size} />;
    case 'AWS Redshift':
      return <RedshiftLogo size={size} />;
    default:
      return <CustomMartLogo size={size} />;
  }
};
