/* Copy the documented request without executing an endpoint. Commands use POSIX quoting. */
(function (root) {
  "use strict";
  const quote = value => "'" + String(value).replace(/'/g, "'\"'\"'") + "'";

  function buildCurl(spec, path, method, origin) {
    const operation = spec.paths[path][method];
    const server = operation.servers?.[0] || spec.paths[path].servers?.[0] || spec.servers?.[0];
    const base = new URL(server?.url || "/", origin);
    const url = new URL(base.href.replace(/\/$/, "") + path);
    for (const parameter of operation.parameters || []) {
      if (parameter.in !== "query") continue;
      const value = parameter.example ?? parameter.schema?.example ?? parameter.schema?.default;
      if (value !== undefined) {
        url.searchParams.set(parameter.name, typeof value === "object" ? JSON.stringify(value) : String(value));
      } else if (parameter.required) {
        url.searchParams.set(parameter.name, "");
      }
    }
    const parts = ["curl", "-X", method.toUpperCase(), quote(url.href), "-H", quote("Accept: application/json")];
    const content = operation.requestBody?.content;
    if (content) {
      const type = content["application/json"] ? "application/json" : Object.keys(content)[0];
      const media = content[type];
      const example = Object.hasOwn(media, "example") ? media.example : Object.values(media.examples || {})[0]?.value;
      if (example === undefined) throw new Error("No request body example is available. Refresh the API schema.");
      parts.push("-H", quote("Content-Type: " + type), "--data-raw", quote(typeof example === "string" && type !== "application/json" ? example : JSON.stringify(example)));
    }
    return parts.join(" ");
  }

  function plugin(system) {
    const React = system.React;
    class CopyButton extends React.Component {
      constructor(props) {
        super(props);
        this.state = { message: "", busy: false };
      }
      copy = async event => {
        event?.stopPropagation();
        this.setState({ message: "", busy: true });
        try {
          const { path, method } = this.props;
          const spec = system.specSelectors.specJson().toJS();
          const command = buildCurl(spec, path, method, root.location.origin);
          if (!root.navigator.clipboard?.writeText) throw new Error("Clipboard unavailable. Use HTTPS or localhost and allow clipboard access.");
          await root.navigator.clipboard.writeText(command);
          this.setState({ message: "Copied", busy: false });
        } catch (error) {
          this.setState({ message: "Copy failed: " + error.message, busy: false });
        }
      };
      render() {
        return React.createElement("div", { className: "docs-curl" },
          React.createElement("button", { type: "button", className: "docs-curl-button", onClick: this.copy, disabled: this.state.busy,
            "aria-label": "Copy cURL", title: "Copy cURL — documented example. Add your authentication credentials before running." },
            React.createElement("svg", { width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 2, "aria-hidden": "true" },
              React.createElement("rect", { x: 9, y: 9, width: 12, height: 12, rx: 2 }),
              React.createElement("path", { d: "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" }))),
          React.createElement("span", { role: "status", "aria-live": "polite" }, this.state.message));
      }
    }
    return { wrapComponents: {
      OperationSummary: Original => class extends React.Component {
        renderCopy = () => React.createElement(CopyButton, {
          key: this.props.operationProps.get("path") + this.props.operationProps.get("method"),
          path: this.props.operationProps.get("path"), method: this.props.operationProps.get("method")
        });
        // Use Swagger UI's existing header copy slot, beside authorization and expand.
        getComponent = (name, ...args) => name === "CopyToClipboardBtn"
          ? this.renderCopy : this.props.getComponent(name, ...args);
        render() {
          return React.createElement(Original, { ...this.props, getComponent: this.getComponent });
        }
      }
    } };
  }
  root.FrappeDocsCurl = { buildCurl, plugin };
})(typeof window === "undefined" ? globalThis : window);
