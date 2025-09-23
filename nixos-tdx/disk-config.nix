{
  disko.devices = {
    disk = {
      main = {
        type = "disk";
        device = "/dev/nvme0";  # Adjust based on your server
        content = {
          type = "gpt";
          partitions = {
            ESP = {
              size = "512M";
              type = "EF00";
              content = {
                type = "filesystem";
                format = "vfat";
                mountpoint = "/boot";
                mountOptions = [
                  "defaults"
                  "umask=0077"
                ];
              };
            };
            
            swap = {
              size = "8G";  # Adjust based on your RAM
              content = {
                type = "swap";
                randomEncryption = true;
              };
            };
            
            root = {
              size = "100%";
              content = {
                type = "filesystem";
                format = "ext4";
                mountpoint = "/";
                mountOptions = [
                  "defaults"
                  "noatime"
                ];
              };
            };
          };
        };
      };
    };
  };
}
