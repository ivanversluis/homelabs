// Offline renderer for the provisioned Go notification templates.
// Only the Grafana functions used here are provided; no network or secrets.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"regexp"
	"text/template"
)

type value struct{ Value float64 }
type alert struct {
	Status, DashboardURL, PanelURL, GeneratorURL string
	Labels, Annotations                          map[string]string
	Values                                       map[string]value
}
type alerts []alert

func (a alerts) Firing() alerts   { return a.withStatus("firing") }
func (a alerts) Resolved() alerts { return a.withStatus("resolved") }
func (a alerts) withStatus(status string) alerts {
	var result alerts
	for _, item := range a {
		if item.Status == status {
			result = append(result, item)
		}
	}
	return result
}

type notification struct {
	Alerts       alerts
	CommonLabels map[string]string
	ExternalURL  string
}
type input struct {
	Template, Title, Message string
	Cases                    []notification
}

func render(t *template.Template, name string, data any) string {
	var output bytes.Buffer
	if err := t.ExecuteTemplate(&output, name, data); err != nil {
		panic(err)
	}
	return output.String()
}

func main() {
	var in input
	if err := json.NewDecoder(os.Stdin).Decode(&in); err != nil {
		panic(err)
	}
	funcs := template.FuncMap{
		"reReplaceAll": func(pattern, replacement, text string) string {
			return regexp.MustCompile(pattern).ReplaceAllString(text, replacement)
		},
	}
	t := template.Must(template.New("group").Funcs(funcs).Parse(in.Template))
	template.Must(t.New("title").Parse(in.Title))
	template.Must(t.New("message").Parse(in.Message))
	results := make([]map[string]string, 0, len(in.Cases))
	for _, n := range in.Cases {
		for _, a := range n.Alerts {
			for key, source := range a.Annotations {
				// Grafana alert-rule annotation templates expose these variables.
				annotation := template.Must(template.New("annotation").Funcs(funcs).Parse(
					"{{ $labels := .Labels }}{{ $values := .Values }}" + source))
				a.Annotations[key] = render(annotation, "annotation", a)
			}
		}
		results = append(results, map[string]string{
			"title": render(t, "title", n), "message": render(t, "message", n),
		})
	}
	if err := json.NewEncoder(os.Stdout).Encode(results); err != nil {
		panic(fmt.Errorf("encode results: %w", err))
	}
}
