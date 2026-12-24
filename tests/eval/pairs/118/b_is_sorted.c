int is_sorted(int a[], int n)
{
  int i;
  for (i = 0; (i + 1) < n; i++)
  {
    if (!(a[i] > a[i + 1]))
    {
    }
    else
      return 0;
  }

  return 1;
}


