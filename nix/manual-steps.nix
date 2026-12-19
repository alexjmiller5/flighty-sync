# Human steps nix cannot perform. Published to the host's `manual.steps` option
# when the consuming configuration declares one (a manual renderer); no-op otherwise.
{ config, lib, options, pkgs, ... }:
let cfg = config.services.flighty-sync;
in
{
  config = lib.optionalAttrs (options ? manual.steps) {
    manual.steps = lib.mkIf cfg.enable {
      flighty-sync = {
        title = "Open Flighty and finish iCloud sync";
        owner = "flighty-sync";
        desktop = true;
        body = ''
          If activation stopped at the App Store administrator prompt, rerun the
          system switch from a desktop Terminal and enter the administrator
          password when the App Store helper asks. Then open Flighty on this Mac,
          complete its first-run screens and any Apple/iCloud sign-in or
          purchase-restore prompt with the same account as the existing Flighty
          library, and let its flights finish syncing; compare the list with a
          fresh Flighty export. Do not create a second account or import the
          flights again. A populated local database proves local availability
          only; Flighty Sync separately verifies source freshness and Soma
          enrollment before its nightly sync counts as active.
        '';
        verify = ''
          test -d /Applications/Flighty.app && test -s "$HOME/Library/Containers/com.flightyapp.flighty/Data/Documents/MainFlightyDatabase.db"
        '';
        redo = "After replacing this Mac, signing out of iCloud, or resetting Flighty data.";
      };
      flighty-sync-enrollment = {
        title = "Enroll Flighty Sync and verify a complete run";
        owner = "flighty-sync";
        desktop = true;
        body = ''
          After Flighty's library has hydrated, in a desktop Terminal:
          `flighty-sync configure --hub-url <soma hub URL>`, then
          `flighty-sync inspect` and `flighty-sync verify-export <csv>` on a
          current official Flighty CSV export.

          The Soma operator publishes the cataloged `flights` table (`soma sync`
          from an enrolled operator terminal) and mints a dedicated consumer token
          with exactly the grants `flighty-sync scopes` prints:
          `soma token create flighty-sync --scopes "$(flighty-sync scopes)"`.
          Never substitute an operator, full-replica or another consumer's token.
          Enter it without shell history:

          ```zsh
          (
            read -rs 'flighty_sync_token?Flighty Sync consumer token: ' || exit
            printf '\n'
            printf '%s' "$flighty_sync_token" | flighty-sync login --token-stdin
          )
          ```

          Login validates the grants and saves the credential in native Keychain,
          which the scheduled user agent must be able to read. If source access is
          denied, grant `${cfg.appInstallPath}` Full Disk Access in System
          Settings, Privacy & Security. Run `flighty-sync doctor` in the desktop
          Terminal (SSH shells cannot read this Keychain credential), then
          `launchctl kickstart gui/$(id -u)/org.flighty-sync` and inspect
          `flighty-sync status`: a success includes verified archive readback and
          matching Soma rows. iCloud freshness stays unverified until a known
          Flighty change has propagated from another device.
        '';
        verify = ''
          launchctl print gui/$(id -u)/org.flighty-sync | /usr/bin/grep -q 'last exit code = 0' &&
          flighty-sync status | ${pkgs.jq}/bin/jq -e '.state == "success"'
        '';
        redo = "After replacing the Mac, resetting Keychain, changing the source or service, or revoking the consumer credential.";
      };
    };
  };
}
