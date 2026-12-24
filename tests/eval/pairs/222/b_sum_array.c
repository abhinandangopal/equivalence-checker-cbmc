int sum_array(int a[], int n)
{
  int s = 0;
  int i;
  for (i = 0; n > i; i++)
    s = a[i] + s;

  return s;
}


